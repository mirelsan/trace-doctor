"""Command-line interface for Trace Doctor."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .core import Finding, TraceFormatError, check_spans, parse_spans


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trace-doctor",
        description="Lint OpenTelemetry GenAI traces before ingestion.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("check", help="check an OTLP/JSON trace file")
    check.add_argument("trace_file", help="trace file path, or - for stdin")
    check.add_argument("--format", choices=("text", "json"), default="text")
    check.add_argument(
        "--strict",
        action="store_true",
        help="treat warnings as failures for the exit code",
    )
    check.add_argument(
        "--no-approval-warn",
        action="store_true",
        help="disable the approval-wait heuristic warning",
    )
    return parser


def _summary(findings: list[Finding], span_count: int) -> dict[str, int]:
    return {
        "spans": span_count,
        "errors": sum(f.severity == "error" for f in findings),
        "warnings": sum(f.severity == "warn" for f in findings),
        "findings": len(findings),
    }


def _print_text(findings: list[Finding], span_count: int) -> None:
    summary = _summary(findings, span_count)
    if not findings:
        print(f"OK: {span_count} span(s), no findings")
        return
    for finding in findings:
        span = finding.span_id or "-"
        print(
            f"{finding.severity.upper():5} {finding.rule} span={span} "
            f"name={finding.span_name or '-'}: {finding.message}"
        )
        print(f"      fix: {finding.fix}")
    print(
        f"Checked {summary['spans']} span(s): "
        f"{summary['errors']} error(s), {summary['warnings']} warning(s)"
    )


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command != "check":  # pragma: no cover - argparse enforces this
        return 2

    try:
        text = sys.stdin.read() if args.trace_file == "-" else Path(args.trace_file).read_text(encoding="utf-8")
        spans = parse_spans(text)
    except (OSError, TraceFormatError) as error:
        if args.format == "json":
            print(json.dumps({"error": str(error), "summary": None, "findings": []}, indent=2))
        else:
            print(f"error: {error}", file=sys.stderr)
        return 2

    findings = check_spans(spans, approval_warn=not args.no_approval_warn)
    summary = _summary(findings, len(spans))
    if args.format == "json":
        print(
            json.dumps(
                {
                    "summary": summary,
                    "findings": [finding.to_dict() for finding in findings],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        _print_text(findings, len(spans))

    if summary["errors"] or (args.strict and summary["warnings"]):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
