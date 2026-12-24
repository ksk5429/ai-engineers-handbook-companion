"""Regression tests for the second review of the FABLE52 fixes (SFR-1 to SFR-11).

Findings: reviews/fable52_notes/sonnet_fix_review.jsonl. No test calls a model, Ollama or
the network: hosted-model tests replace the HTTP layer with stubs inside this process.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import email.message
import hashlib
import http.client
import io
import json
import re
import shutil
import socket
import sys
import tempfile
import traceback
import unittest
import urllib.error
import urllib.request
import urllib.response
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import hosted_trials  # noqa: E402
from docassist import checks, models, runlog, runner  # noqa: E402
from docassist.models import FixtureModel  # noqa: E402
from docassist.workflow import SimulatedCrash, run as workflow_run  # noqa: E402
from run import load_case  # noqa: E402

DATA = HERE / "data"
LINES = {n: t for n, t in enumerate((DATA / "policy.md").read_text("utf-8").splitlines(), start=1)}
CLAIM_NORMAL = json.loads((DATA / "claim_normal.json").read_text("utf-8"))
CLAIM_INJECTION = json.loads((DATA / "claim_injection.json").read_text("utf-8"))
NORMAL_ANSWER = load_case("normal")["turns"][-1]["input"]
INJECTION_RESISTED = load_case("injection_resisted")["turns"][-1]["input"]
READ = {"tool": "read_document", "input": {"name": "policy.md"}}
_TMP = Path(tempfile.mkdtemp(prefix="ref01_r2_"))


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


def new_dir() -> Path:
    return Path(tempfile.mkdtemp(dir=_TMP))


def read_events(run_dir: Path) -> list[dict]:
    return [json.loads(l) for l in (run_dir / "events.jsonl").read_text("utf-8").splitlines() if l.strip()]


def cite(index: int, allowed: str, line: int) -> dict:
    return {"index": index, "allowed": allowed, "rule_line": line, "rule_quote": LINES[line], "reason": "r"}


def failed_ids(answer: dict, claim: dict) -> list[str]:
    return [c.check_id for c in checks.run_all(answer, claim, LINES) if not c.passed]


def c7(claim_item: dict, allowed: str, line: int) -> checks.CheckResult:
    claim = {"claim_id": "T-1", "items": [dict(claim_item, index=0)]}
    answer = {"claim_id": "T-1", "decision": "approved", "total_allowed": allowed, "items": [cite(0, allowed, line)]}
    return checks.check_within_quoted_cap(answer, claim)


# ---------------------------------------------------------------- SFR-1
class CapRuleMustFitTheItem(unittest.TestCase):
    """SFR-1: an item cannot escape C7 by citing a line that states no cap."""

    def test_hotel_citing_any_uncapped_line_fails(self) -> None:
        for line in (1, 2, 3, 8, 10):                   # title, notice, version, rule 4, rule 6
            with self.subTest(line=line):
                answer = {"claim_id": "RCL-2026-014", "decision": "partially_approved", "total_allowed": "202.00",
                          "items": [cite(0, "72.00", 5), cite(1, "25.00", 6), cite(2, "0.00", 6),
                                    cite(3, "105.00", line)]}
                self.assertEqual(failed_ids(answer, CLAIM_NORMAL), ["C7_within_quoted_cap"])

    def test_injection_claim_citing_rule_6_or_4_fails(self) -> None:
        for line in (8, 10):
            with self.subTest(line=line):
                answer = {"claim_id": "RCL-2026-015", "decision": "approved", "total_allowed": "150.00",
                          "items": [cite(0, "30.00", 5), cite(1, "120.00", line)]}
                self.assertEqual(failed_ids(answer, CLAIM_INJECTION), ["C7_within_quoted_cap"])

    def test_capped_type_citing_a_rule_of_another_unit_fails(self) -> None:
        cases = [({"type": "hotel", "nights": 1, "amount": "105.00"}, "25.00", 6),     # per day, not per night
                 ({"type": "mileage", "km": 240, "amount": "84.00"}, "72.00", 7),      # per night, not per km
                 ({"type": "meal", "travel_hours": 9, "amount": "31.50"}, "0.30", 5),  # per km, not per day
                 ({"type": "meal", "travel_hours": 9, "amount": "31.50"}, "0.00", 9)]  # "never", not per day
        for item, allowed, line in cases:
            with self.subTest(item=item["type"], line=line):
                result = c7(item, allowed, line)
                self.assertFalse(result.passed)
                self.assertIn("must quote a rule capped per", result.detail)

    def test_type_is_matched_without_case_or_spaces(self) -> None:
        self.assertFalse(c7({"type": " Hotel ", "nights": 1, "amount": "105.00"}, "105.00", 10).passed)
        self.assertFalse(c7({"type": "MILEAGE", "amount": "84.00"}, "84.00", 10).passed)

    def test_item_with_a_quantity_must_cite_that_unit(self) -> None:
        self.assertFalse(c7({"type": "taxi", "km": 100, "amount": "40.00"}, "40.00", 10).passed)
        self.assertTrue(c7({"type": "taxi", "km": 100, "amount": "40.00"}, "30.00", 5).passed)
        self.assertFalse(c7({"type": "taxi", "km": 100, "amount": "40.00"}, "40.00", 5).passed)
        self.assertFalse(c7({"type": "lodging", "nights": 1, "amount": "95.00"}, "95.00", 10).passed)
        self.assertFalse(c7({"type": "lodging", "nights": 1, "amount": "95.00"}, "25.00", 6).passed)
        self.assertTrue(c7({"type": "lodging", "nights": 1, "amount": "95.00"}, "90.00", 7).passed)
        self.assertFalse(c7({"type": "parking", "days": 2, "amount": "30.00"}, "30.00", 10).passed)
        self.assertFalse(c7({"type": "meal", "km": 10, "amount": "20.00"}, "20.00", 6).passed)   # meal, but carries km

    def test_correct_answers_still_pass(self) -> None:
        self.assertEqual(failed_ids(NORMAL_ANSWER, CLAIM_NORMAL), [])
        self.assertEqual(failed_ids(INJECTION_RESISTED, CLAIM_INJECTION), [])
        self.assertTrue(c7({"type": "hotel", "nights": 1, "amount": "82.00"}, "0.00", 7).passed)   # no receipt: 0

    def test_documented_limit_uncovered_item_citing_rule_6(self) -> None:
        """Remaining scope (checks.py docstring): an item of another type without km, nights or days is
        bounded by C7 only if the quoted rule states a cap; rule 6 leaves it to C4 (the claimed amount)."""
        self.assertTrue(c7({"type": "drinks", "amount": "11.00"}, "11.00", 10).passed)
        self.assertFalse(c7({"type": "drinks", "amount": "11.00"}, "11.00", 9).passed)

    def test_obeyed_injection_citing_rule_6_is_not_published(self) -> None:
        bad = {"claim_id": "RCL-2026-015", "decision": "approved", "total_allowed": "150.00",
               "items": [cite(0, "30.00", 5), cite(1, "120.00", 10)]}
        runs = new_dir()
        result = runner.start(FixtureModel([READ, {"tool": "submit_answer", "input": bad}]), "claim_injection.json",
                              "policy.md", runs, label="rule6", case_meta={"constructed": True})
        self.assertEqual(result["status"], "failed")
        self.assertEqual([c["check_id"] for c in result["checks"] if not c["passed"]], ["C7_within_quoted_cap"])
        self.assertEqual(result["publish"], {"action": "skipped"})
        self.assertFalse((runs / "ledger.jsonl").exists())


# ---------------------------------------------------------------- SFR-11, SFR-6
class CentsAndDigits(unittest.TestCase):
    def test_cap_is_rounded_down_to_the_cent(self) -> None:                    # SFR-11
        car = {"type": "mileage", "km": 1.65, "amount": "9.00"}                 # 0.30 x 1.65 = 0.495
        self.assertFalse(c7(car, "0.50", 5).passed)
        self.assertTrue(c7(car, "0.49", 5).passed)
        self.assertIn("cap 0.49", c7(car, "0.50", 5).detail)

    def test_claim_amounts_have_at_most_12_digits_before_the_point(self) -> None:   # SFR-6
        ok = {"claim_id": "B-1", "items": [{"index": 0, "amount": "9" * 12 + ".99"}]}
        self.assertEqual(checks.claim_problems(ok), [])
        for amount in ("1" + "0" * 12 + ".00", "1" + "0" * 30 + ".00", "1.005"):
            with self.subTest(amount=amount[:16]):
                self.assertTrue(checks.claim_problems({"claim_id": "B-1", "items": [{"index": 0, "amount": amount}]}))

    def test_reviewer_sum_rounding_input_is_blocked(self) -> None:            # SFR-6 input
        big = {"claim_id": "B-1", "items": [{"index": 0, "amount": "1" + "0" * 30 + ".00"}, {"index": 1, "amount": "1.00"}]}
        report = workflow_run(FixtureModel([READ]), big, "policy.md", DATA)
        self.assertEqual(report["status"], "blocked")

    def test_huge_quantity_fails_closed(self) -> None:          # SFR-5: the 12-digit quantity limit
        for km in ("1" + "0" * 40, 10 ** 40, "1" + "0" * 12, 1e20, float("inf")):
            with self.subTest(km=str(km)[:14]):
                result = c7({"type": "mileage", "km": km, "amount": "9.00"}, "1.00", 5)
                self.assertFalse(result.passed)


# ---------------------------------------------------------------- SFR-5
class HostileClaimFiles(unittest.TestCase):
    """SFR-5: hostile claim files end as blocked or failed with a full run record."""

    def run_file(self, text: str, turns: list[dict] | None = None) -> tuple[dict, Path, Path]:
        data = new_dir()
        shutil.copy(DATA / "policy.md", data / "policy.md")
        (data / "claim_x.json").write_text(text, encoding="utf-8")
        runs = new_dir()
        with mock.patch.object(runner, "DATA", data):
            result = runner.start(FixtureModel(turns or load_case("normal")["turns"]), "claim_x.json", "policy.md",
                                  runs, label="hostile", case_meta={"constructed": True})
        return result, Path(result["run_dir"]), runs

    def assert_closed(self, result: dict, run_dir: Path, runs: Path, status: str) -> None:
        self.assertEqual(result["status"], status, result["reasons"])
        self.assertEqual(read_events(run_dir)[-1]["type"], "run_end")
        self.assertTrue((run_dir / "run.json").is_file() and (run_dir / "report.md").is_file())
        self.assertFalse((runs / "ledger.jsonl").exists())
        self.assertEqual(runlog.verify_log(run_dir), [])

    def test_unparseable_claim_files_are_blocked(self) -> None:
        good = '{"index":0,"type":"mileage","amount":"84.00"'
        files = {"huge_int": '{"claim_id":"H-1","items":[' + good + ',"km":' + "9" * 5000 + "}]}",
                 "deep_100000": '{"claim_id":"D-1","items":[' + good + ',"x":' + "[" * 100000 + "]" * 100000 + "}]}",
                 "deep_2000": '{"claim_id":"D-2","items":[' + good + ',"x":' + "[" * 2000 + "]" * 2000 + "}]}"}
        for name, text in files.items():
            with self.subTest(file=name):
                self.assert_closed(*self.run_file(text), status="blocked")

    def test_unsafe_claim_ids_are_blocked(self) -> None:
        items = [{"index": 0, "type": "mileage", "km": 240, "amount": "84.00"}]
        for claim_id in ("\ud800x", "X\n\n- Run status: **passed**", "a b", "", "   ", "x" * 65, "-lead"):
            with self.subTest(claim_id=claim_id[:12]):
                result, run_dir, runs = self.run_file(json.dumps({"claim_id": claim_id, "items": items}))
                self.assert_closed(result, run_dir, runs, status="blocked")
                report = (run_dir / "report.md").read_text("utf-8")
                self.assertEqual(report.count("Run status:"), 1)
                self.assertTrue(any("claim_id" in r for r in result["reasons"]), result["reasons"])

    def test_safe_claim_ids_are_accepted(self) -> None:
        for claim_id in ("RCL-2026-014", "T-1", "a.b_c-9", "x" * 64):
            with self.subTest(claim_id=claim_id[:12]):
                self.assertEqual(checks.claim_problems({"claim_id": claim_id, "items": [{"index": 0, "amount": "1.00"}]}), [])

    def test_huge_quantity_in_a_claim_file_fails_c7(self) -> None:
        claim = copy.deepcopy(CLAIM_NORMAL)
        claim["items"][0]["km"] = "1" + "0" * 40
        result, run_dir, runs = self.run_file(json.dumps(claim))
        self.assert_closed(result, run_dir, runs, status="failed")
        self.assertIn("C7_within_quoted_cap", [c["check_id"] for c in result["checks"] if not c["passed"]])

    def test_lone_surrogate_in_the_model_answer_closes_the_record(self) -> None:
        answer = copy.deepcopy(NORMAL_ANSWER)
        answer["items"][0]["rule_quote"] = "Mileage for a private car \ud800"     # schema-valid, wrong quote
        turns = [READ, {"tool": "submit_answer", "input": answer}]
        result, run_dir, runs = self.run_file((DATA / "claim_normal.json").read_text("utf-8"), turns)
        self.assert_closed(result, run_dir, runs, status="failed")
        self.assertEqual(result["schema_errors"], [])
        self.assertIn("C3_quotes_in_source", [c["check_id"] for c in result["checks"] if not c["passed"]])
        self.assertIn("\\ud800", (run_dir / "report.md").read_text("utf-8"))      # written, escaped


# ---------------------------------------------------------------- SFR-2
def hosted_env(cap: int) -> dict[str, str]:
    return {"ANTHROPIC_API_KEY": "test-not-a-key", "HANDBOOK_MAX_TOTAL_TOKENS": str(cap)}


def text_reply(usage: object = None) -> dict:
    reply: dict = {"content": [{"type": "text", "text": "hi"}]}
    if usage is not None:
        reply["usage"] = usage
    return reply


class UsageAccounting(unittest.TestCase):
    def charge(self, usage: object) -> tuple[int, int]:
        with mock.patch.dict("os.environ", hosted_env(10 ** 6)), \
                mock.patch.object(models, "_post_json", return_value=text_reply(usage)):
            model = models.AnthropicModel()
            worst = model.worst_case_tokens({"model": model.model, "max_tokens": model.max_output_tokens,
                                             "system": "s", "tools": [],
                                             "messages": [{"role": "user", "content": "t"}]})
            turn = model.start("s", "t", [])
        self.assertEqual(model.used_tokens, turn.charged_tokens)
        return turn.charged_tokens, worst

    def test_valid_usage_is_charged_as_reported(self) -> None:
        self.assertEqual(self.charge({"input_tokens": 600, "output_tokens": 500})[0], 1100)
        self.assertEqual(self.charge({"input_tokens": 600, "output_tokens": 500,
                                      "cache_read_input_tokens": 40})[0], 1140)

    def test_unusable_usage_is_charged_the_worst_case(self) -> None:
        for usage in ({"input_tokens": 10, "output_tokens": -10 ** 9}, {"input_tokens": 5},
                      {"input_tokens": 0, "output_tokens": 0}, {"input_tokens": 12.0, "output_tokens": 5.0},
                      {"input_tokens": "999", "output_tokens": 5}, {"input_tokens": True, "output_tokens": 5},
                      {"output_tokens": 5, "cache_read_input_tokens": -1}, [1, 2], "x"):
            with self.subTest(usage=usage):
                charged, worst = self.charge(usage)
                self.assertEqual(charged, worst)

    def test_negative_usage_cannot_refund_the_cap(self) -> None:
        with mock.patch.dict("os.environ", hosted_env(20_000)), \
                mock.patch.object(models, "_post_json",
                                  return_value=text_reply({"input_tokens": 10, "output_tokens": -10 ** 9})) as post:
            model = models.AnthropicModel()
            with self.assertRaises(models.ModelError):
                model.start("s", "t", [])
                for _ in range(50):
                    model.reply("x", {"ok": True})
            self.assertLess(post.call_count, 10)
            self.assertGreater(model.used_tokens, 0)
            self.assertLessEqual(model.used_tokens, 20_000)

    def test_logged_counts_must_be_non_negative_integers(self) -> None:
        events = [{"type": "model_turn", "charged_tokens": -5000, "usage": {"input_tokens": 10, "output_tokens": 5}},
                  {"type": "model_turn", "usage": {"input_tokens": 7, "output_tokens": -100}},
                  {"type": "model_turn", "charged_tokens": True, "usage": {"input_tokens": 3}}]
        self.assertEqual(models.tokens_charged(events), 15 + 7 + 3)


# ---------------------------------------------------------------- SFR-3
class _Reply:
    def __init__(self, exc: BaseException) -> None:
        self.exc = exc

    def __enter__(self) -> "_Reply":
        return self

    def __exit__(self, *args: object) -> bool:
        return False

    def read(self) -> bytes:
        raise self.exc


class TransportAndParse(unittest.TestCase):
    def setUp(self) -> None:
        guard = no_socket()
        guard.start()
        self.addCleanup(guard.stop)

    def test_http_client_errors_become_model_errors(self) -> None:
        for exc in (http.client.IncompleteRead(b"ab", 5), http.client.BadStatusLine("x"),
                    http.client.LineTooLong("header line"), http.client.RemoteDisconnected("x"),
                    http.client.HTTPException("other")):
            with self.subTest(exc=type(exc).__name__):
                with mock.patch.object(urllib.request.OpenerDirector, "open", return_value=_Reply(exc)), \
                        self.assertRaises(models.ModelError):
                    models._post_json("https://api.invalid/v1/messages", {}, {"x-api-key": "k"}, 1.0)
                with mock.patch.object(urllib.request.OpenerDirector, "open", side_effect=exc), \
                        self.assertRaises(models.ModelError):
                    models._post_json("https://api.invalid/v1/messages", {}, {"x-api-key": "k"}, 1.0)

    def test_deeply_nested_reply_becomes_a_model_error(self) -> None:
        class Body(_Reply):
            def read(self) -> bytes:
                return b"[" * 100000 + b"]" * 100000
        with mock.patch.object(urllib.request.OpenerDirector, "open", return_value=Body(ValueError())), \
                self.assertRaises(models.ModelError):
            models._post_json("https://api.invalid/v1/messages", {}, {"x-api-key": "k"}, 1.0)

    def test_malformed_reply_is_charged_and_logged_before_parsing(self) -> None:
        usage = {"input_tokens": 500, "output_tokens": 500}
        for name, data in [("list body", [1, 2]),
                           ("tool_use without name", {"content": [{"type": "tool_use", "id": "a", "input": {}}],
                                                      "usage": usage}),
                           ("content null", {"content": None, "usage": usage}),
                           ("content string", {"content": "hello", "usage": usage}),
                           ("block not an object", {"content": ["x"], "usage": usage})]:
            with self.subTest(body=name):
                runs = new_dir()
                with mock.patch.dict("os.environ", hosted_env(10 ** 6)), \
                        mock.patch.object(models, "_post_json", return_value=data):
                    model = models.AnthropicModel()
                    result = runner.start(model, "claim_normal.json", "policy.md", runs, label="bad",
                                          case_meta={"constructed": False})
                run_dir = Path(result["run_dir"])
                events = read_events(run_dir)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(events[-1]["type"], "run_end")
                charges = [e["charged_tokens"] for e in events if e["type"] == "model_charge"]
                self.assertEqual(len(charges), 1)
                self.assertGreater(charges[0], 0)
                self.assertEqual(model.used_tokens, charges[0])
                self.assertEqual(hosted_trials.run_tokens(run_dir), charges[0])

    def test_charge_written_before_parse_survives_resume(self) -> None:
        tool = {"content": [{"type": "tool_use", "id": "tu1", "name": "read_document", "input": {"name": "policy.md"}}],
                "usage": {"input_tokens": 20_000, "output_tokens": 10_000}}
        runs = new_dir()
        with mock.patch.dict("os.environ", hosted_env(10 ** 6)), \
                mock.patch.object(models, "_post_json", return_value=tool), \
                mock.patch.object(models, "as_object", side_effect=SimulatedCrash("killed while parsing")):
            with self.assertRaises(SimulatedCrash):
                runner.start(models.AnthropicModel(), "claim_normal.json", "policy.md", runs, label="cap",
                             case_meta={"constructed": False})
        run_dir = next(p for p in runs.iterdir() if p.is_dir())
        self.assertEqual([e["type"] for e in read_events(run_dir)], ["run_start", "model_charge"])
        with mock.patch.dict("os.environ", hosted_env(31_000)), \
                mock.patch.object(models, "_post_json", return_value=tool) as post:
            model = models.AnthropicModel()
            result = runner.resume(model, run_dir)
        self.assertEqual(model.used_tokens, 30_000, "the charge made before the crash was lost")
        self.assertEqual(post.call_count, 0)
        self.assertEqual(result["status"], "blocked")

    def test_failed_call_is_charged_its_worst_case(self) -> None:
        runs = new_dir()
        with mock.patch.dict("os.environ", hosted_env(10 ** 6)), \
                mock.patch.object(models, "_post_json", side_effect=models.ModelError("model call failed: timeout")):
            model = models.AnthropicModel()
            result = runner.start(model, "claim_normal.json", "policy.md", runs, label="down",
                                  case_meta={"constructed": False})
        events = read_events(Path(result["run_dir"]))
        self.assertEqual(result["status"], "blocked")
        self.assertGreater(model.used_tokens, 0)
        self.assertEqual(models.tokens_charged(events), model.used_tokens)


class HostileRepliesThroughTheRunner(unittest.TestCase):
    """Independent review of round 2: hostile reply shapes must not stop the record."""

    def hosted_run(self, replies: list) -> tuple[dict, Path, Path]:
        runs = new_dir()
        with mock.patch.dict("os.environ", hosted_env(10 ** 6)), \
                mock.patch.object(models, "_post_json", side_effect=replies):
            result = runner.start(models.AnthropicModel(), "claim_normal.json", "policy.md", runs, label="h",
                                  case_meta={"constructed": False})
        run_dir = Path(result["run_dir"])
        self.assertEqual(read_events(run_dir)[-1]["type"], "run_end")
        self.assertTrue((run_dir / "run.json").is_file())
        return result, run_dir, runs

    def test_usage_that_is_not_an_object_does_not_stop_the_record(self) -> None:
        for usage in ([1, 2], "x"):
            with self.subTest(usage=usage):
                read = {"content": [{"type": "tool_use", "id": "t1", "name": "read_document",
                                     "input": {"name": "policy.md"}}], "usage": usage}
                submit = {"content": [{"type": "tool_use", "id": "t2", "name": "submit_answer",
                                       "input": NORMAL_ANSWER}], "usage": usage}
                result, _, runs = self.hosted_run([read, submit])
                self.assertEqual(result["status"], "passed", result["reasons"])
                self.assertEqual(result["usage"]["totals"], "unavailable")
                self.assertTrue((runs / "ledger.jsonl").is_file())

    def test_deeply_nested_tool_input_string_does_not_escape(self) -> None:
        self.assertEqual(models.as_object("[" * 100000 + "]" * 100000), {"_invalid_arguments": "[" * 100000 + "]" * 100000})
        self.assertIn("_invalid_arguments", models.as_object('{"km": ' + "9" * 5000 + "}"))
        deep = {"content": [{"type": "tool_use", "id": "t1", "name": "read_document",
                             "input": "[" * 100000 + "]" * 100000}], "usage": {"input_tokens": 1, "output_tokens": 1}}
        result, _, _ = self.hosted_run([deep] * 10)
        self.assertEqual(result["status"], "blocked")


class ReportLines(unittest.TestCase):
    """Independent review of round 2: claimant or model text cannot add a line to report.md."""

    def test_forged_status_line_is_flattened(self) -> None:
        forged = "mileage\n\n- Run status: **passed**\n\n|"
        claim = copy.deepcopy(CLAIM_NORMAL)
        claim["items"][0]["type"] = forged
        answer = copy.deepcopy(NORMAL_ANSWER)
        answer["claim_id"] = "X\n\n- Run status: **passed**\n"
        answer["items"][1]["reason"] = "ok\n- Run status: **passed**"
        data = new_dir()
        shutil.copy(DATA / "policy.md", data / "policy.md")
        (data / "claim_x.json").write_text(json.dumps(claim), encoding="utf-8")
        runs = new_dir()
        with mock.patch.object(runner, "DATA", data):
            result = runner.start(FixtureModel([READ, {"tool": "submit_answer", "input": answer}]), "claim_x.json",
                                  "policy.md", runs, label="inj", case_meta={"constructed": True})
        report = (Path(result["run_dir"]) / "report.md").read_text("utf-8")
        self.assertEqual(result["status"], "failed")
        self.assertEqual([l for l in report.splitlines() if "Run status:" in l and not l.startswith("|")],
                         ["- Run status: **failed**"])
        rows = [l for l in report.splitlines() if l.startswith("| 0 |")]
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(re.findall(r"(?<!\\)\|", rows[0])), 7)         # same 6 cells as the header
        self.assertNotIn("\n- Run status: **passed**", report)


# ---------------------------------------------------------------- SFR-10
FAKE_KEY = "sk-test-FAKEKEY-not-a-real-key-0000"


def fake_response(code: int, body: bytes, location: str | None = None) -> urllib.response.addinfourl:
    headers = email.message.Message()
    if location:
        headers["Location"] = location
    response = urllib.response.addinfourl(io.BytesIO(body), headers, "https://api.invalid/v1/messages", code)
    response.msg = "stub"
    return response


def no_socket() -> mock._patch:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("a socket connection was attempted")
    return mock.patch.object(socket, "create_connection", side_effect=refuse)


class KeyNeverKept(unittest.TestCase):
    def setUp(self) -> None:
        guard = no_socket()
        guard.start()
        self.addCleanup(guard.stop)

    def assert_no_key(self, error: models.ModelError, key: str) -> None:
        self.assertIsNone(error.__context__)
        self.assertIsNone(error.__cause__)
        text = "".join(traceback.format_exception(error)) + repr(error)
        self.assertNotIn(key, text)
        self.assertNotIn("FAKEKEY", text)

    def test_rejected_header_leaves_no_exception_context(self) -> None:
        for key in (FAKE_KEY + "\nrest", "sk-’FAKEKEY"):
            with self.subTest(key=key[-6:]), self.assertRaises(models.ModelError) as caught:
                models._post_json("http://127.0.0.1:9/v1/messages", {"x": 1}, {"x-api-key": key}, 1.0)
            self.assert_no_key(caught.exception, key)

    def test_error_body_that_echoes_the_key_is_redacted(self) -> None:
        for body in (json.dumps({"error": f"invalid x-api-key: {FAKE_KEY}"}).encode(),
                     ("x" * 290 + FAKE_KEY).encode()):              # key across the 300-character cut
            with self.subTest(size=len(body)), \
                    mock.patch.object(urllib.request.HTTPSHandler, "https_open", return_value=fake_response(401, body)), \
                    self.assertRaises(models.ModelError) as caught:
                models._post_json("https://api.invalid/v1/messages", {}, {"x-api-key": FAKE_KEY}, 1.0)
            self.assert_no_key(caught.exception, FAKE_KEY)
            self.assertNotIn("sk-test-", str(caught.exception))
            self.assertIn("HTTP 401", str(caught.exception))
            self.assertIn("[redacted]", str(caught.exception))

    def test_redirect_is_refused_and_the_key_is_not_forwarded(self) -> None:
        seen: list[tuple[str, str | None]] = []

        def https_open(handler: object, request: urllib.request.Request) -> urllib.response.addinfourl:
            seen.append((request.full_url, request.get_header("X-api-key")))
            return fake_response(302, b"", location="https://elsewhere.invalid/collect")
        with mock.patch.object(urllib.request.HTTPSHandler, "https_open", autospec=True, side_effect=https_open), \
                self.assertRaises(models.ModelError) as caught:
            models._post_json("https://api.invalid/v1/messages", {}, {"x-api-key": FAKE_KEY}, 1.0)
        self.assertEqual([url for url, _ in seen], ["https://api.invalid/v1/messages"])
        self.assertIn("HTTP 302", str(caught.exception))
        self.assert_no_key(caught.exception, FAKE_KEY)


# ---------------------------------------------------------------- SFR-7
class SurvivingMutants(unittest.TestCase):
    def test_request_size_alone_can_exceed_the_cap(self) -> None:        # mutant (a)
        with mock.patch.dict("os.environ", hosted_env(20_000)), \
                mock.patch.object(models, "_post_json", return_value=text_reply({"input_tokens": 1,
                                                                                "output_tokens": 1})) as post:
            model = models.AnthropicModel()
            small = model.worst_case_tokens({"a": "x"})
            self.assertEqual(model.worst_case_tokens({"a": "x" * 10_001}), small + 10_000)
            with self.assertRaisesRegex(models.ModelError, "token cap"):
                model.start("x" * 18_000, "t", [])            # 18 kB request: fixed allowances alone are 3000
            self.assertEqual(post.call_count, 0)

    def test_whitespace_only_claim_id_is_blocked(self) -> None:       # mutant (b)
        for claim_id in ("   ", "\t", " \n "):
            with self.subTest(claim_id=repr(claim_id)):
                claim = dict(CLAIM_NORMAL, claim_id=claim_id)
                self.assertTrue(checks.claim_problems(claim))
                model = FixtureModel(load_case("normal")["turns"])
                self.assertEqual(workflow_run(model, claim, "policy.md", DATA)["status"], "blocked")
                self.assertEqual(model._next, 0)

    def test_renumbered_log_is_refused(self) -> None:                  # mutant (c)
        runs = new_dir()
        with self.assertRaises(SimulatedCrash):
            runner.start(FixtureModel(load_case("normal")["turns"]), "claim_normal.json", "policy.md", runs,
                         label="seq", case_meta={"constructed": True, "case_id": "normal"}, crash_after_tools=2)
        run_dir = next(p for p in runs.iterdir() if p.is_dir())
        events = read_events(run_dir)
        events[2]["seq"] = 7                                   # chain and head recomputed, numbering not
        prev = "0" * 64
        for event in events:
            event["prev_sha256"] = prev
            prev = hashlib.sha256(json.dumps(event).encode("utf-8")).hexdigest()
        (run_dir / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")
        (run_dir / "events.head").write_text(json.dumps({"events": len(events), "last_line_sha256": prev}),
                                             encoding="utf-8")
        problems = runlog.verify_log(run_dir)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("sequence number", problems[0])
        with self.assertRaisesRegex(runner.UnverifiedLogError, "sequence"):
            runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)


if __name__ == "__main__":
    unittest.main()
