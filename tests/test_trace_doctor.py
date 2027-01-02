import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from trace_doctor.cli import main  # noqa: E402
from trace_doctor.core import check_spans, parse_spans  # noqa: E402


def rules(findings):
    return {finding.rule for finding in findings}


class ParserTests(unittest.TestCase):
    def test_otlp_envelope_and_attribute_types(self):
        spans = parse_spans((ROOT / "examples" / "valid-trace.json").read_text())
        self.assertEqual(len(spans), 4)
        chat = spans[1]
        self.assertEqual(chat.attributes["gen_ai.response.finish_reasons"], ["tool_call"])
        self.assertEqual(chat.attributes["gen_ai.usage.input_tokens"], 120)
        self.assertAlmostEqual(chat.attributes["gen_ai.usage.cost"], 0.0012)

    def test_array_single_span_and_jsonl_bonus(self):
        array = json.dumps([{"name": "root", "spanId": "1", "attributes": {}}])
        single = json.dumps({"name": "root", "spanId": "1", "attributes": {}})
        jsonl = '{"name":"root","spanId":"1","attributes":{}}\n{"name":"child","spanId":"2","parentSpanId":"1","attributes":{}}'
        self.assertEqual(len(parse_spans(array)), 1)
        self.assertEqual(len(parse_spans(single)), 1)
        self.assertEqual(len(parse_spans(jsonl)), 2)


class RuleTests(unittest.TestCase):
    def test_valid_example_has_no_findings(self):
        spans = parse_spans((ROOT / "examples" / "valid-trace.json").read_text())
        self.assertEqual(check_spans(spans), [])

    def test_invalid_example_covers_rules(self):
        spans = parse_spans((ROOT / "examples" / "invalid-trace.json").read_text())
        found = rules(check_spans(spans))
        self.assertTrue(
            {
                "finish-reason-invalid",
                "tool-call-id-missing",
                "cost-attribute-unreadable",
                "cache-read-exceeds-input-tokens",
                "orphan-span",
                "approval-wait-mixed-with-execution",
            }.issubset(found)
        )

    def test_finish_reason_missing_is_warn_and_non_llm_is_ignored(self):
        payload = [
            {
                "name": "chat demo",
                "spanId": "1",
                "attributes": {"gen_ai.operation.name": "chat"},
            },
            {"name": "db query", "spanId": "2", "parentSpanId": "1", "attributes": {}},
        ]
        findings = check_spans(parse_spans(json.dumps(payload)))
        self.assertEqual([(f.rule, f.severity) for f in findings], [("finish-reason-missing", "warn")])

    def test_provider_finish_reason_spellings_are_accepted(self):
        for value in ("stop", "tool_calls", "end_turn", "tool_use"):
            payload = [
                {
                    "name": "chat demo",
                    "spanId": "1",
                    "attributes": {
                        "gen_ai.operation.name": "chat",
                        "gen_ai.response.finish_reasons": [value],
                    },
                }
            ]
            self.assertEqual(check_spans(parse_spans(json.dumps(payload))), [])

    def test_tool_name_and_numeric_cost(self):
        payload = [
            {
                "name": "execute_tool",
                "spanId": "1",
                "attributes": {
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.call.id": "call_1",
                    "gen_ai.usage.cost": "0.01",
                },
            }
        ]
        found = rules(check_spans(parse_spans(json.dumps(payload))))
        self.assertEqual(found, {"tool-name-missing", "cost-not-numeric"})

    def test_cache_read_tokens_cannot_exceed_input_tokens(self):
        def payload(total, cached):
            attributes = {
                "gen_ai.operation.name": "chat",
                "gen_ai.response.finish_reasons": ["stop"],
            }
            if total is not None:
                attributes["gen_ai.usage.input_tokens"] = total
            if cached is not None:
                attributes["gen_ai.usage.cache_read.input_tokens"] = cached
            return [{"name": "chat demo", "spanId": "1", "attributes": attributes}]

        findings = check_spans(parse_spans(json.dumps(payload(100, 150))))
        self.assertEqual(
            [(f.rule, f.severity) for f in findings],
            [("cache-read-exceeds-input-tokens", "error")],
        )
        # Cached tokens are part of the total: equal or lower is fine, and
        # a missing or non-numeric side cannot be compared.
        for total, cached in ((100, 100), (100, 80), (None, 150), (100, None), ("100", 150)):
            self.assertEqual(check_spans(parse_spans(json.dumps(payload(total, cached)))), [])

    def test_approval_warn_can_be_disabled(self):
        spans = parse_spans((ROOT / "examples" / "invalid-trace.json").read_text())
        self.assertNotIn(
            "approval-wait-mixed-with-execution",
            rules(check_spans(spans, approval_warn=False)),
        )


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        env = {"PYTHONPATH": str(ROOT / "src")}
        return subprocess.run(
            [sys.executable, "-m", "trace_doctor", *args],
            cwd=ROOT,
            env={**__import__("os").environ, **env},
            text=True,
            capture_output=True,
            check=False,
        )

    def test_exit_codes_and_json_output(self):
        valid = self.run_cli("check", "examples/valid-trace.json", "--format", "json")
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertEqual(json.loads(valid.stdout)["summary"]["errors"], 0)

        invalid = self.run_cli("check", "examples/invalid-trace.json", "--format", "json")
        self.assertEqual(invalid.returncode, 1)
        self.assertGreaterEqual(json.loads(invalid.stdout)["summary"]["errors"], 4)

        missing = self.run_cli("check", "examples/does-not-exist.json")
        self.assertEqual(missing.returncode, 2)

    def test_warn_only_exit_zero_unless_strict(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "warn.json"
            path.write_text(
                json.dumps(
                    [
                        {
                            "name": "execute_tool search",
                            "spanId": "1",
                            "attributes": {
                                "gen_ai.operation.name": "execute_tool",
                                "gen_ai.tool.name": "search",
                                "gen_ai.tool.call.id": "call_1",
                                "agent.approval.wait_ms": 1000,
                            },
                        }
                    ]
                )
            )
            self.assertEqual(main(["check", str(path)]), 0)
            self.assertEqual(main(["check", str(path), "--strict"]), 1)
            self.assertEqual(main(["check", str(path), "--strict", "--no-approval-warn"]), 0)


if __name__ == "__main__":
    unittest.main()
