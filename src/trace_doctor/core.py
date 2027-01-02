"""Deterministic pre-ingestion checks for OpenTelemetry GenAI traces.

The module intentionally uses only the Python standard library.  It accepts
OTLP/JSON envelopes as exported by collectors/SDKs, a bare list of spans, a
single span object, and (as a small bonus) JSONL with one span/sample per line.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

# Canonical values from the GenAI output-messages schema.  A few provider
# spellings are accepted for gen_ai.response.finish_reasons to avoid turning
# a provider's documented vocabulary into a false positive; internal
# camelCase values such as "toolUse" are still reported.
CANONICAL_FINISH_REASONS = {
    "stop",
    "length",
    "content_filter",
    "tool_call",
    "error",
}
ACCEPTED_FINISH_REASONS = CANONICAL_FINISH_REASONS | {
    "tool_calls",       # OpenAI-compatible provider spelling
    "function_call",    # legacy provider spelling
    "end_turn",         # Anthropic
    "max_tokens",       # Anthropic
    "stop_sequence",    # Anthropic
    "tool_use",         # Anthropic
    "safety",           # normalized Google-style value
    "recitation",       # normalized Google-style value
}

CHAT_OPERATIONS = {"chat", "generate_content", "text_completion", "realtime_inference"}
COST_ALLOWLIST = {
    "gen_ai.usage.cost",
    "langfuse.observation.cost_details",
}
APPROVAL_WAIT_ATTRIBUTES = {
    "agent.approval.wait_ms",
    "approval.wait_ms",
    "gen_ai.approval.wait_ms",
    "permission.approval.wait_ms",
    "tool.approval.wait_ms",
}
APPROVAL_EVENT_NAMES = {
    "agent.approval.wait",
    "approval.wait",
    "gen_ai.approval.wait",
    "permission.approval",
    "permission.approval.wait",
    "tool.approval.wait",
}


@dataclass(frozen=True)
class Span:
    name: str
    span_id: str
    trace_id: str = ""
    parent_span_id: str = ""
    attributes: dict[str, Any] = field(default_factory=dict)
    events: tuple[dict[str, Any], ...] = ()
    start_time_unix_nano: int | None = None
    end_time_unix_nano: int | None = None


@dataclass(frozen=True)
class Finding:
    severity: str  # "error" or "warn"
    rule: str
    span_id: str
    span_name: str
    message: str
    fix: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


class TraceFormatError(ValueError):
    """Raised when the input cannot be interpreted as trace spans."""


def _otlp_value(value: Any) -> Any:
    """Convert an OTLP AnyValue JSON object to a Python value."""
    if not isinstance(value, dict):
        return value
    if "stringValue" in value:
        return value["stringValue"]
    if "intValue" in value:
        try:
            return int(value["intValue"])
        except (TypeError, ValueError):
            return value["intValue"]
    if "doubleValue" in value:
        try:
            return float(value["doubleValue"])
        except (TypeError, ValueError):
            return value["doubleValue"]
    if "boolValue" in value:
        return bool(value["boolValue"])
    if "arrayValue" in value:
        array = value.get("arrayValue") or {}
        return [_otlp_value(item) for item in array.get("values", [])]
    if "kvlistValue" in value:
        kvlist = value.get("kvlistValue") or {}
        return _attributes(kvlist.get("values", []))
    if "bytesValue" in value:
        return value["bytesValue"]
    return value


def _attributes(raw: Any) -> dict[str, Any]:
    """Normalize OTLP attribute lists and plain attribute dictionaries."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return {str(key): _otlp_value(value) for key, value in raw.items()}
    if isinstance(raw, list):
        result: dict[str, Any] = {}
        for item in raw:
            if isinstance(item, dict) and "key" in item:
                result[str(item["key"])] = _otlp_value(item.get("value"))
        return result
    return {}


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _span(raw: dict[str, Any]) -> Span:
    events: list[dict[str, Any]] = []
    for event in raw.get("events") or []:
        if isinstance(event, dict):
            normalized = dict(event)
            normalized["attributes"] = _attributes(event.get("attributes"))
            events.append(normalized)
    return Span(
        name=str(raw.get("name") or ""),
        span_id=str(raw.get("spanId") or raw.get("span_id") or raw.get("id") or ""),
        trace_id=str(raw.get("traceId") or raw.get("trace_id") or ""),
        parent_span_id=str(
            raw.get("parentSpanId") or raw.get("parent_span_id") or raw.get("parentId") or ""
        ),
        attributes=_attributes(raw.get("attributes")),
        events=tuple(events),
        start_time_unix_nano=_int_or_none(
            raw.get("startTimeUnixNano") or raw.get("start_time_unix_nano")
        ),
        end_time_unix_nano=_int_or_none(raw.get("endTimeUnixNano") or raw.get("end_time_unix_nano")),
    )


def _looks_like_span(value: Any) -> bool:
    return isinstance(value, dict) and (
        "spanId" in value or "span_id" in value or ("name" in value and "attributes" in value)
    )


def extract_spans(payload: Any) -> list[Span]:
    """Extract spans from supported JSON payload shapes."""
    spans: list[Span] = []

    if isinstance(payload, dict) and "resourceSpans" in payload:
        for resource_span in payload.get("resourceSpans") or []:
            if not isinstance(resource_span, dict):
                continue
            for scope_span in resource_span.get("scopeSpans") or []:
                if not isinstance(scope_span, dict):
                    continue
                for raw_span in scope_span.get("spans") or []:
                    if isinstance(raw_span, dict):
                        spans.append(_span(raw_span))
        return spans

    if isinstance(payload, dict) and isinstance(payload.get("spans"), list):
        return [_span(item) for item in payload["spans"] if isinstance(item, dict)]

    if _looks_like_span(payload):
        return [_span(payload)]

    if isinstance(payload, list):
        for item in payload:
            if _looks_like_span(item):
                spans.append(_span(item))
            elif isinstance(item, dict) and "resourceSpans" in item:
                spans.extend(extract_spans(item))
        return spans

    raise TraceFormatError(
        "expected OTLP/JSON with resourceSpans, a list of spans, or a single span object"
    )


def load_spans(path: str | Path) -> list[Span]:
    """Load spans from a JSON or JSONL file; ``-`` reads stdin in the CLI."""
    text = Path(path).read_text(encoding="utf-8")
    return parse_spans(text)


def parse_spans(text: str) -> list[Span]:
    text = text.strip()
    if not text:
        raise TraceFormatError("input is empty")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as json_error:
        # Bonus JSONL support: one span/sample object per non-empty line.
        spans: list[Span] = []
        try:
            for line in text.splitlines():
                if line.strip():
                    spans.extend(extract_spans(json.loads(line)))
        except (json.JSONDecodeError, TraceFormatError):
            raise TraceFormatError(f"invalid JSON/JSONL: {json_error.msg}") from json_error
        if not spans:
            raise TraceFormatError("no spans found in JSONL input")
        return spans

    spans = extract_spans(payload)
    if not spans:
        raise TraceFormatError("no spans found in input")
    return spans


def _operation(span: Span) -> str:
    value = span.attributes.get("gen_ai.operation.name")
    if isinstance(value, str) and value:
        return value
    # Common span names are "chat <model>" and "execute_tool <tool>".
    first = span.name.strip().split(maxsplit=1)[0] if span.name.strip() else ""
    return first


def _is_chat_span(span: Span) -> bool:
    if _operation(span) in CHAT_OPERATIONS:
        return True
    attrs = span.attributes
    return bool(
        attrs.get("openinference.span.kind") == "LLM"
        or "gen_ai.request.model" in attrs
        or "gen_ai.response.model" in attrs
        or "gen_ai.output.messages" in attrs
    )


def _finish_values(span: Span) -> tuple[list[Any], bool]:
    """Return finish-reason values and whether any finish field was present."""
    values: list[Any] = []
    present = False

    for key in ("gen_ai.response.finish_reasons", "gen_ai.response.finish_reason"):
        if key in span.attributes:
            present = True
            raw = span.attributes[key]
            values.extend(raw if isinstance(raw, list) else [raw])

    output_messages = span.attributes.get("gen_ai.output.messages")
    if isinstance(output_messages, str):
        try:
            output_messages = json.loads(output_messages)
        except json.JSONDecodeError:
            output_messages = None
    if isinstance(output_messages, list):
        for message in output_messages:
            if isinstance(message, dict) and "finish_reason" in message:
                present = True
                values.append(message["finish_reason"])

    return values, present


def _check_finish_reason(span: Span) -> Iterable[Finding]:
    if not _is_chat_span(span):
        return
    values, present = _finish_values(span)
    if not present or not values:
        yield Finding(
            severity="warn",
            rule="finish-reason-missing",
            span_id=span.span_id,
            span_name=span.name,
            message="chat span has no gen_ai.response.finish_reasons",
            fix="Record finish reasons as an array, e.g. [\"stop\"] or [\"tool_call\"].",
        )
        return
    for value in values:
        if not isinstance(value, str) or value not in ACCEPTED_FINISH_REASONS:
            yield Finding(
                severity="error",
                rule="finish-reason-invalid",
                span_id=span.span_id,
                span_name=span.name,
                message=f"finish reason {value!r} is not a standard GenAI value",
                fix=(
                    "Normalize to stop, length, content_filter, tool_call, or error "
                    "(provider spellings such as tool_calls/end_turn are accepted)."
                ),
            )


def _check_tool_span(span: Span) -> Iterable[Finding]:
    if _operation(span) != "execute_tool":
        return
    if not span.attributes.get("gen_ai.tool.call.id"):
        yield Finding(
            severity="error",
            rule="tool-call-id-missing",
            span_id=span.span_id,
            span_name=span.name,
            message="execute_tool span has no gen_ai.tool.call.id",
            fix="Copy the provider tool-call ID onto the execute_tool span.",
        )
    if not span.attributes.get("gen_ai.tool.name"):
        yield Finding(
            severity="error",
            rule="tool-name-missing",
            span_id=span.span_id,
            span_name=span.name,
            message="execute_tool span has no gen_ai.tool.name",
            fix="Set gen_ai.tool.name to the executed tool's name.",
        )


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_cost(span: Span) -> Iterable[Finding]:
    for key, value in sorted(span.attributes.items()):
        lower = key.lower()
        if "cost" not in lower:
            continue
        if key in COST_ALLOWLIST:
            if key == "gen_ai.usage.cost" and not _is_number(value):
                yield Finding(
                    severity="error",
                    rule="cost-not-numeric",
                    span_id=span.span_id,
                    span_name=span.name,
                    message=f"{key} must be numeric, got {type(value).__name__}",
                    fix="Emit gen_ai.usage.cost as a number (USD total) or omit it and send token usage.",
                )
            continue
        # Status/source companions are metadata, but the cost-bearing custom
        # key itself is the unreadable part reported by hermes-otel.
        if lower.endswith((".status", ".source", "_status", "_source")):
            continue
        yield Finding(
            severity="error",
            rule="cost-attribute-unreadable",
            span_id=span.span_id,
            span_name=span.name,
            message=f"cost is stored in non-standard attribute {key!r}",
            fix=(
                "Also emit numeric gen_ai.usage.cost (or langfuse.observation.cost_details "
                "for Langfuse) so backends can read the total."
            ),
        )


def _check_cache_read_tokens(span: Span) -> Iterable[Finding]:
    # gen_ai.usage.input_tokens is the total input token count, cached
    # tokens included, so the cached part can never exceed the total.
    total = span.attributes.get("gen_ai.usage.input_tokens")
    cached = span.attributes.get("gen_ai.usage.cache_read.input_tokens")
    if not (_is_number(total) and _is_number(cached)):
        return
    if float(cached) > float(total):
        yield Finding(
            severity="error",
            rule="cache-read-exceeds-input-tokens",
            span_id=span.span_id,
            span_name=span.name,
            message=(
                f"gen_ai.usage.cache_read.input_tokens ({float(cached):g}) exceeds "
                f"gen_ai.usage.input_tokens ({float(total):g})"
            ),
            fix=(
                "Report gen_ai.usage.input_tokens as the total input tokens "
                "including cached tokens, so it is at least "
                "gen_ai.usage.cache_read.input_tokens."
            ),
        )


def _check_orphans(spans: list[Span]) -> Iterable[Finding]:
    known_ids = {span.span_id for span in spans if span.span_id}
    for span in spans:
        parent = span.parent_span_id.strip()
        if parent and parent not in known_ids:
            yield Finding(
                severity="error",
                rule="orphan-span",
                span_id=span.span_id,
                span_name=span.name,
                message=f"parentSpanId {parent!r} is not present in the trace file",
                fix="Export the parent span too, or clear parentSpanId for a true root span.",
            )


def _approval_wait_ms(span: Span) -> float | None:
    for key in APPROVAL_WAIT_ATTRIBUTES:
        value = span.attributes.get(key)
        if _is_number(value) and float(value) > 0:
            return float(value)
    for event in span.events:
        if str(event.get("name") or "") in APPROVAL_EVENT_NAMES:
            attrs = event.get("attributes") or {}
            for key in ("duration_ms", "wait_ms", "approval.wait_ms"):
                value = attrs.get(key)
                if _is_number(value) and float(value) > 0:
                    return float(value)
            return 0.0  # Event present, duration unknown.
    return None


def _check_approval(span: Span, *, enabled: bool) -> Iterable[Finding]:
    if not enabled or _operation(span) != "execute_tool":
        return
    wait_ms = _approval_wait_ms(span)
    if wait_ms is None:
        return
    detail = f" ({wait_ms:g} ms)" if wait_ms else ""
    yield Finding(
        severity="warn",
        rule="approval-wait-mixed-with-execution",
        span_id=span.span_id,
        span_name=span.name,
        message=f"approval wait{detail} is recorded on the execute_tool span",
        fix=(
            "Record approval waiting as a separate child span/event with its own duration "
            "so tool execution latency is not inflated."
        ),
    )


def check_spans(spans: list[Span], *, approval_warn: bool = True) -> list[Finding]:
    findings: list[Finding] = []
    for span in spans:
        findings.extend(_check_finish_reason(span))
        findings.extend(_check_tool_span(span))
        findings.extend(_check_cost(span))
        findings.extend(_check_cache_read_tokens(span))
        findings.extend(_check_approval(span, enabled=approval_warn))
    findings.extend(_check_orphans(spans))
    return findings
