# Trace Doctor

Trace Doctor is a local CLI that lints OpenTelemetry GenAI agent traces before ingestion so broken tool calls, unreadable cost attributes, orphan spans, and approval-wait latency do not silently distort observability backends.

It is intentionally small: Python standard library only, OTLP/JSON first, text or JSON output, and CI-friendly exit codes. It does not send traces anywhere.

## Quickstart (<2 min)

```bash
python3 -m pip install -e .
trace-doctor check examples/invalid-trace.json
trace-doctor check examples/valid-trace.json
```

The invalid example exits with code `1`; the valid example exits with code `0`.

Without installing:

```bash
PYTHONPATH=src python3 -m trace_doctor check examples/valid-trace.json
```

## Usage

```bash
trace-doctor check <trace-file> [--format text|json] [--strict] [--no-approval-warn]
```

- `--format json` prints a summary plus structured findings.
- `--strict` makes warnings fail the exit code too.
- `--no-approval-warn` disables the approval-wait heuristic.
- Use `-` as the trace file to read from stdin.

Exit codes:

| Code | Meaning |
|---:|---|
| 0 | No errors; warnings may be present unless `--strict` is used |
| 1 | At least one error, or a warning with `--strict` |
| 2 | File missing, unreadable, or not a supported trace shape |

## Supported input

Primary input is OTLP/JSON:

```text
resourceSpans -> scopeSpans -> spans
```

Trace Doctor also accepts a bare JSON array of spans, a single span object,
`{"spans": [...]}`, plain attribute dictionaries, and JSONL with one span per
line as a small bonus. JSONL is not the focus of the MVP.

OTLP attribute values (`stringValue`, `intValue`, `doubleValue`, `boolValue`,
`arrayValue`, and `kvlistValue`) are normalized before checks run.

## Rules

| Rule | Severity | What it catches |
|---|---|---|
| `finish-reason-invalid` | error | A present finish reason is not a standard GenAI value, e.g. internal `toolUse` instead of `tool_call` |
| `finish-reason-missing` | warn | A chat span has no `gen_ai.response.finish_reasons` |
| `tool-call-id-missing` | error | An `execute_tool` span has no `gen_ai.tool.call.id` |
| `tool-name-missing` | error | An `execute_tool` span has no `gen_ai.tool.name` |
| `cost-attribute-unreadable` | error | Cost is stored only in a custom key such as `hermes.cost.usage` |
| `cost-not-numeric` | error | `gen_ai.usage.cost` is present but not numeric |
| `cache-read-exceeds-input-tokens` | error | `gen_ai.usage.cache_read.input_tokens` is greater than `gen_ai.usage.input_tokens` |
| `orphan-span` | error | `parentSpanId` points to a span absent from the file |
| `approval-wait-mixed-with-execution` | warn | Approval wait is recorded on the `execute_tool` span itself |

Canonical finish reasons are `stop`, `length`, `content_filter`, `tool_call`,
and `error`. A few documented provider spellings (`tool_calls`,
`function_call`, `end_turn`, `max_tokens`, `stop_sequence`, `tool_use`,
`safety`, `recitation`) are accepted to avoid false positives.

For cost, emit numeric `gen_ai.usage.cost` for a backend-readable USD total,
or `langfuse.observation.cost_details` when targeting Langfuse. Custom cost
keys may remain as metadata, but they should not be the only place cost lives.

`gen_ai.usage.input_tokens` is the total input token count, cached tokens
included, so `gen_ai.usage.cache_read.input_tokens` can never be larger than
it. When it is, the exporter is likely reporting only the uncached part as
the total, which understates input usage in every backend. Thanks to
Dohyeon Kim for suggesting this check.

### Approval-wait contract

There is no universal OpenTelemetry GenAI convention for approval waiting yet,
so this rule is a configurable warning. It fires when an `execute_tool` span
carries one of these attributes with a positive millisecond value:

- `agent.approval.wait_ms`
- `approval.wait_ms`
- `gen_ai.approval.wait_ms`
- `permission.approval.wait_ms`
- `tool.approval.wait_ms`

It also fires for approval-wait events on the tool span. The recommended shape
is a separate child span for approval waiting, so execution latency stays
execution latency.

## Examples

- `examples/valid-trace.json` — root agent span, chat span, separate approval
  span, and tool span with standard attributes.
- `examples/invalid-trace.json` — sanitized failure shapes: `toolUse`, custom
  cost key, cache-read tokens exceeding total input tokens, orphan parent,
  missing tool-call ID, and approval wait mixed into tool execution.

## When NOT to use

- When you need a hosted tracing platform, dashboards, evals, or long-term
  trace storage.
- When your exporter does not produce OTLP/JSON or span JSON that can be
  inspected locally.
- When you need automatic fixes in production instrumentation rather than a
  pre-ingestion lint report.
- When you need full semantic-convention registry validation; use
  OpenTelemetry Weaver for schema/policy conformance.

## Feedback

Open an issue with a sanitized trace file, the backend you use, the rule that
fired or should have fired, and what you expected to see. Please remove
prompts, outputs, credentials, and personal data before sharing a trace.

## Development

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
PYTHONPATH=src python3 -m trace_doctor check examples/invalid-trace.json --format json
```

See `PREFLIGHT.md` for incumbent/convention checks.

## Status and limitations

Early MVP (0.1.0). It has been tested against sanitized fixtures anchored in
public issue reports and common OTLP/JSON shapes, not yet against a broad set
of real third-party trace exports. Backend mappings vary: a rule firing means
"this attribute shape is likely to be missed or misread", not that every
backend behaves identically. The approval-wait rule is a heuristic warning
because there is no universal convention for it yet.
