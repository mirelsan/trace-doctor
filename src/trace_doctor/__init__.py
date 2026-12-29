"""Trace Doctor: a local linter for OpenTelemetry GenAI traces."""

from .core import Finding, Span, TraceFormatError, check_spans, load_spans, parse_spans

__all__ = [
    "Finding",
    "Span",
    "TraceFormatError",
    "check_spans",
    "load_spans",
    "parse_spans",
]

__version__ = "0.1.0"
