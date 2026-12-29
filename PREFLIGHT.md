# Preflight — incumbents, conventions, and issue anchors

Consulted on 2026-12-28 (America/Sao_Paulo). This is a point-in-time check,
not a claim that no other tool exists.

## Verdict

No ready-made equivalent was found that covers exactly the five Trace Doctor
rules as a small local `check <trace-file>` CLI with CI exit codes. The
closest partial incumbent is OpenTelemetry Weaver: it validates telemetry
against semantic-convention registries and custom policies, but it is a
general schema/policy system rather than an opinionated GenAI agent-trace
linter for finish reasons, tool-call IDs, backend-readable cost, orphan
parents, and approval-wait mixing.

## Incumbents checked

- **OpenTelemetry Weaver** — registry check, diff/generate, and live-check
  against a semantic-convention registry; live-check can ingest OTLP or JSON
  samples and report missing attributes, type mismatches, deprecated
  attributes, and invalid enum values. Partial overlap: generic conformance.
  Gap: no out-of-the-box five-rule GenAI agent report, orphan-parent check,
  backend cost readability rule, or approval-wait heuristic.
  Source: https://github.com/open-telemetry/weaver/issues/557
- **Arize Phoenix CLI** — fetches, lists, exports, and annotates traces/spans
  from a Phoenix instance and can set up instrumentation. It is a client for
  a running Phoenix project, not a standalone pre-ingestion trace-file linter.
  Source: https://arize.com/docs/phoenix/sdk-api-reference/typescript/arizeai-phoenix-cli
- **Langfuse / langfuse-lite** — Langfuse ingests OTLP and maps GenAI
  attributes; langfuse-lite is a local emulator/viewer with CLI commands to
  inspect runs, observations, and trees. It does not lint an exported trace
  file before ingestion with the five rules.
  Sources: https://langfuse.com/docs/langfuse-lite and
  https://langfuse.com/resources/engineering/pydantic-ai-observability-and-evals
- **OpenLIT** — OpenTelemetry-native instrumentation, platform/dashboard,
  cost/GPU monitoring, coding-agent capture, and `openlit doctor` for
  installation diagnostics. No standalone five-rule trace-file check was
  found.
  Source: https://github.com/openlit/openlit/pkgs/container/openlit

## Convention anchors

- GenAI semantic conventions have moved to their own repository; the old
  OpenTelemetry page points there:
  https://opentelemetry.io/docs/specs/semconv/gen-ai/
- The GenAI output-messages schema defines canonical finish reasons:
  `stop`, `length`, `content_filter`, `tool_call`, and `error`:
  https://github.com/open-telemetry/semantic-conventions/blob/v1.37.0/docs/gen-ai/gen-ai-output-messages.json
- `gen_ai.response.finish_reasons` is a recommended string array; examples
  include `["stop"]` and `["stop", "length"]`. Because it is recommended,
  Trace Doctor treats absence on a chat span as a warning, while a present
  non-standard value such as `toolUse` is an error.
- Tool spans use `gen_ai.tool.name` and `gen_ai.tool.call.id`; operation
  names include `chat`, `invoke_agent`, and `execute_tool`.
- Langfuse reads ingested USD cost from `gen_ai.usage.cost` or
  `langfuse.observation.cost_details`; otherwise it infers cost from token
  usage and model definitions. Custom keys such as `hermes.cost.usage` or
  `operation.cost` are not read as cost by Langfuse.
  Source: https://langfuse.com/resources/engineering/pydantic-ai-observability-and-evals

## Issue anchors used for sanitized fixtures

Open issues, also the initial validation targets:

- Span-tree wholeness / `openinference.span.kind`:
  https://github.com/kchong0702/zumi/issues/176
- Cost stored as `hermes.cost.usage` / `.status` / `.source`, unread by
  Langfuse: https://github.com/briancaffey/hermes-otel/issues/825
- Approval wait mixed into tool execution time (80.7s waiting vs 15.9s
  executing in the reported example):
  https://github.com/agentforce314/clawcodex/issues/987

Closed historical references, not outbound targets:

- Internal `toolUse` instead of standard `tool_call`:
  https://github.com/openclaw/openclaw/issues/233001
- `execute_tool` spans missing `gen_ai.tool.call.id`:
  https://github.com/open-telemetry/opentelemetry-python-genai/issues/1320
- Output messages dropped when per-message `finish_reason` is absent; current
  conventions favor `gen_ai.response.finish_reasons`:
  https://github.com/Arize-ai/phoenix/issues/18187

Fixtures copy only attribute names and failure shapes. They contain no real
prompts, outputs, user data, or credentials.
