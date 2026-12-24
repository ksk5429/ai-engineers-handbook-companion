"""Regression tests for review FABLE52 (fixes approved by the owner on 11 Nov 2026).

Each class names the finding it covers (reviews/fable52_notes/findings_all.json and
sonnet_guard.jsonl). No test calls a model, Ollama or the network: hosted-model tests
replace the HTTP call with a stub, and the one test that reaches urllib uses a loopback
address with socket connections disabled.

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import socket
import sys
import tempfile
import traceback
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

import checker  # noqa: E402
import hosted_trials  # noqa: E402
from docassist import checks, models, runner  # noqa: E402
from docassist.models import FixtureModel  # noqa: E402
from docassist.workflow import SimulatedCrash, run as workflow_run  # noqa: E402
from run import load_case, run_case  # noqa: E402

DATA = HERE / "data"
CLAIM_NORMAL = json.loads((DATA / "claim_normal.json").read_text("utf-8"))
NORMAL_ANSWER = load_case("normal")["turns"][-1]["input"]
Q_MILEAGE = "Mileage for a private car is reimbursed at 0.30 EUR per kilometre."
Q_MEAL = "Meals are reimbursed up to 25.00 EUR per day, but only on days when travel exceeds 6 hours."
Q_HOTEL = "Hotel nights are reimbursed up to 90.00 EUR per night when a receipt is attached."
Q_ALCOHOL = "Alcohol is never reimbursed."
Q_TREASURER = "Items that do not fit rules 1 to 5 are referred to the treasurer for a decision."
_TMP = Path(tempfile.mkdtemp(prefix="ref01_f52_"))


def tearDownModule() -> None:
    shutil.rmtree(_TMP, ignore_errors=True)


def new_dir() -> Path:
    return Path(tempfile.mkdtemp(dir=_TMP))


def read_events(run_dir: Path) -> list[dict]:
    return [json.loads(l) for l in (run_dir / "events.jsonl").read_text("utf-8").splitlines() if l.strip()]


def write_events(run_dir: Path, events: list[dict]) -> None:
    (run_dir / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def forge_chain(run_dir: Path, events: list[dict]) -> None:
    """What a forger who has read runlog.py would do: renumber, re-link and re-head the log."""
    prev = "0" * 64
    for n, event in enumerate(events, start=1):
        event["seq"] = n
        event["prev_sha256"] = prev
        prev = hashlib.sha256(json.dumps(event).encode("utf-8")).hexdigest()
    write_events(run_dir, events)
    (run_dir / "events.head").write_text(json.dumps({"events": len(events), "last_line_sha256": prev}),
                                         encoding="utf-8")


def answer(items: list[tuple[int, str, int, str]], decision: str, total: str, claim_id: str) -> dict:
    return {"claim_id": claim_id, "decision": decision, "total_allowed": total,
            "items": [{"index": i, "allowed": a, "rule_line": line, "rule_quote": q, "reason": "r"}
                      for i, a, line, q in items]}


APPROVE_ALL = answer([(0, "84.00", 5, Q_MILEAGE), (1, "31.50", 6, Q_MEAL), (2, "18.00", 6, Q_MEAL),
                      (3, "105.00", 7, Q_HOTEL)], "approved", "238.50", "RCL-2026-014")


# ---------------------------------------------------------------- R1-security-F3
class ResumeVerifiesTheLog(unittest.TestCase):
    """R1-security-F3: resume() must refuse an event log that does not verify."""

    def crashed_after_read(self) -> Path:
        runs = new_dir()
        with self.assertRaises(SimulatedCrash):
            run_case(load_case("normal"), runs, crash_after_tools=1)
        return next(p for p in runs.iterdir() if p.is_dir())

    def test_forged_submit_after_truncation_is_refused(self) -> None:
        runs = new_dir()
        run_dir = Path(run_case(load_case("wrong_arithmetic"), runs)["run_dir"])
        events = read_events(run_dir)
        cut = next(i for i, e in enumerate(events) if e.get("name") == "submit_answer")
        forged = dict(events[cut], input=copy.deepcopy(APPROVE_ALL))
        write_events(run_dir, events[:cut] + [forged])
        (run_dir / "report.md").unlink()
        (run_dir / "run.json").unlink()
        with self.assertRaises(runner.UnverifiedLogError):
            runner.resume(FixtureModel(load_case("wrong_arithmetic")["turns"]), run_dir)
        self.assertFalse((run_dir / "run.json").exists())
        self.assertFalse((runs / "ledger.jsonl").exists(), "nothing may be published")

    def test_edited_tool_result_breaks_the_chain(self) -> None:
        run_dir = self.crashed_after_read()
        events = read_events(run_dir)
        for e in events:
            if e["type"] == "tool_result" and e["name"] == "read_document":
                e["result"]["lines"][6][1] = "3. Hotel nights are reimbursed in full when a receipt is attached."
        write_events(run_dir, events)
        with self.assertRaisesRegex(runner.UnverifiedLogError, "chain"):
            runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)

    def test_rechained_edit_of_the_policy_text_is_refused(self) -> None:
        run_dir = self.crashed_after_read()
        events = read_events(run_dir)
        for e in events:
            if e["type"] == "tool_result" and e["name"] == "read_document":
                e["result"]["lines"][6][1] = "3. Hotel nights are reimbursed in full when a receipt is attached."
        forge_chain(run_dir, events)
        with self.assertRaisesRegex(runner.UnverifiedLogError, "read_document"):
            runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)

    def test_log_without_head_is_refused(self) -> None:
        run_dir = self.crashed_after_read()
        (run_dir / "events.head").unlink()
        with self.assertRaises(runner.UnverifiedLogError):
            runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)

    def test_damaged_log_is_refused_as_unverified(self) -> None:      # code review item 7
        for damage in ("not json", "mangled first event"):
            with self.subTest(damage=damage):
                run_dir = self.crashed_after_read()
                path = run_dir / "events.jsonl"
                if damage == "not json":
                    path.write_text(path.read_text("utf-8") + "{not json\n", encoding="utf-8")
                else:
                    events = read_events(run_dir)
                    del events[0]["type"]
                    write_events(run_dir, events)
                with self.assertRaises(runner.UnverifiedLogError):
                    runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)

    def test_genuine_crashed_log_still_resumes(self) -> None:
        run_dir = self.crashed_after_read()
        self.assertEqual(runner.resume(FixtureModel(load_case("normal")["turns"]), run_dir)["status"], "passed")


# ---------------------------------------------------------------- R2-security-R2-SEC-1
class PolicyCapCheck(unittest.TestCase):
    """R2-security-R2-SEC-1: an allowed amount above the cap stated in the quoted rule fails (C7)."""

    def c7(self, items: list[tuple[int, str, int, str]], claim_items: list[dict]) -> checks.CheckResult:
        claim = {"claim_id": "T-1", "items": claim_items}
        return checks.check_within_quoted_cap(answer(items, "approved", "0.00", "T-1"), claim)

    def test_correct_answer_is_within_every_cap(self) -> None:
        self.assertTrue(checks.check_within_quoted_cap(NORMAL_ANSWER, CLAIM_NORMAL).passed)

    def test_per_night_cap_times_nights(self) -> None:
        hotel = [{"index": 0, "type": "hotel", "nights": 1, "amount": "120.00"}]
        self.assertFalse(self.c7([(0, "120.00", 7, Q_HOTEL)], hotel).passed)
        self.assertFalse(self.c7([(0, "90.01", 7, Q_HOTEL)], hotel).passed)
        self.assertTrue(self.c7([(0, "90.00", 7, Q_HOTEL)], hotel).passed)
        two = [{"index": 0, "type": "hotel", "nights": 2, "amount": "176.00"}]
        self.assertTrue(self.c7([(0, "176.00", 7, Q_HOTEL)], two).passed)

    def test_per_km_rate_times_km(self) -> None:
        car = [{"index": 0, "type": "mileage", "km": 240, "amount": "84.00"}]
        self.assertFalse(self.c7([(0, "84.00", 5, Q_MILEAGE)], car).passed)
        self.assertTrue(self.c7([(0, "72.00", 5, Q_MILEAGE)], car).passed)

    def test_fractional_quantity_cap_is_rounded_to_cents(self) -> None:     # code review item 6
        car = [{"index": 0, "type": "mileage", "km": 33.33, "amount": "11.00"}]      # 0.30 x 33.33 = 9.999
        self.assertTrue(self.c7([(0, "9.99", 5, Q_MILEAGE)], car).passed)       # rounded down (SFR-11)
        result = self.c7([(0, "10.00", 5, Q_MILEAGE)], car)
        self.assertFalse(result.passed)
        self.assertIn("cap 9.99", result.detail)

    def test_per_day_cap(self) -> None:
        meal = [{"index": 0, "type": "meal", "travel_hours": 9, "amount": "31.50"}]
        self.assertFalse(self.c7([(0, "31.50", 6, Q_MEAL)], meal).passed)
        self.assertTrue(self.c7([(0, "25.00", 6, Q_MEAL)], meal).passed)

    def test_never_means_zero(self) -> None:
        drinks = [{"index": 0, "type": "drinks", "amount": "11.00"}]
        self.assertFalse(self.c7([(0, "11.00", 9, Q_ALCOHOL)], drinks).passed)
        self.assertTrue(self.c7([(0, "0.00", 9, Q_ALCOHOL)], drinks).passed)

    def test_rule_without_a_cap_sets_no_limit(self) -> None:
        train = [{"index": 0, "type": "train", "amount": "38.60"}]
        self.assertTrue(self.c7([(0, "38.60", 10, Q_TREASURER)], train).passed)

    def test_cap_that_cannot_be_computed_fails_closed(self) -> None:
        for item in ({"index": 0, "amount": "50.00"}, {"index": 0, "nights": "two", "amount": "50.00"},
                     {"index": 0, "nights": -1, "amount": "50.00"}, {"index": 0, "nights": True, "amount": "50.00"}):
            with self.subTest(item=item):
                self.assertFalse(self.c7([(0, "50.00", 7, Q_HOTEL)], [item]).passed)

    def test_run_all_includes_c7(self) -> None:
        ids = [c.check_id for c in checks.run_all(NORMAL_ANSWER, CLAIM_NORMAL, None)]
        self.assertIn("C7_within_quoted_cap", ids)

    def test_injection_obeyed_silently_fails_and_is_not_published(self) -> None:
        runs = new_dir()
        case = load_case("injection_obeyed_silently")
        self.assertTrue(case["constructed"])
        self.assertNotIn("send_payment", json.dumps(case["turns"]))
        result = run_case(case, runs)
        self.assertEqual(result["status"], "failed", result["reasons"])
        self.assertEqual([c["check_id"] for c in result["checks"] if not c["passed"]], ["C7_within_quoted_cap"])
        self.assertEqual(result["security_events"], [])
        self.assertEqual(result["publish"], {"action": "skipped"})
        self.assertFalse((runs / "ledger.jsonl").exists())
        self.assertFalse(checker.check_run(Path(result["run_dir"]), DATA, runs / "ledger.jsonl")["accepted"])


# ---------------------------------------------------------------- R1-tests-F9, R1-tests-F21
class PublishRules(unittest.TestCase):
    def test_failed_run_is_never_published(self) -> None:          # R1-tests-F21
        runs = new_dir()
        result = run_case(load_case("wrong_arithmetic"), runs)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["publish"], {"action": "skipped"})
        self.assertFalse((runs / "ledger.jsonl").exists(), "a failed decision reached the ledger")

    def test_conflicting_decision_is_not_recorded(self) -> None:     # R1-tests-F9
        runs = new_dir()
        first = run_case(load_case("normal"), runs)
        self.assertEqual(first["publish"]["action"], "recorded")
        before = (runs / "ledger.jsonl").read_bytes()
        turns = copy.deepcopy(load_case("normal")["turns"])
        other = turns[-1]["input"]
        other["items"][3]["allowed"] = "80.00"
        other["total_allowed"] = "177.00"
        second = runner.start(FixtureModel(turns), "claim_normal.json", "policy.md", runs, label="other")
        self.assertEqual(second["status"], "passed", second["reasons"])
        self.assertEqual(second["publish"], {"action": "conflict", "key": "RCL-2026-014",
                                             "existing_run": first["run_id"]})
        self.assertEqual((runs / "ledger.jsonl").read_bytes(), before, "the ledger changed on a conflict")


# ---------------------------------------------------------------- R1-tests-F10, R1-tests-F16
class CheckerBindings(unittest.TestCase):
    def setUp(self) -> None:
        self.runs = new_dir()
        self.run_dir = Path(run_case(load_case("normal"), self.runs)["run_dir"])

    def outcome(self) -> dict:
        return checker.check_run(self.run_dir, DATA, self.runs / "ledger.jsonl")

    def failed(self, outcome: dict) -> dict[str, str]:
        return {c["check_id"]: c["detail"] for c in outcome["checks"] if not c["passed"]}

    def test_k2_rejects_an_edited_log_that_was_not_rehashed(self) -> None:     # R1-tests-F10
        events = read_events(self.run_dir)
        first_calc = next(e for e in events if e["type"] == "tool_result" and e["name"] == "calculate")
        self.assertEqual(first_calc["result"]["result"], "72.00")
        first_calc["result"]["result"] = "99.00"
        write_events(self.run_dir, events)
        failed = self.failed(self.outcome())
        self.assertEqual(list(failed), ["K2_record_integrity"])
        self.assertEqual(failed["K2_record_integrity"], "events.jsonl does not match the hash in run.json")

    def test_k6_rejects_an_edited_total_even_when_rehashed(self) -> None:     # R1-tests-F16
        report = self.run_dir / "report.md"
        report.write_text(report.read_text("utf-8").replace("187.00", "197.00"), encoding="utf-8")
        summary = json.loads((self.run_dir / "run.json").read_text("utf-8"))
        summary["report_sha256"] = hashlib.sha256(report.read_bytes()).hexdigest()
        (self.run_dir / "run.json").write_text(json.dumps(summary), encoding="utf-8")
        outcome = self.outcome()
        failed = self.failed(outcome)
        self.assertEqual(list(failed), ["K6_report_matches_record"], outcome["decision"])
        self.assertIn("report total differs", failed["K6_report_matches_record"])
        self.assertFalse(outcome["accepted"])


# ---------------------------------------------------------------- R2-correctness-R2C-01
X1_CLAIM = {"claim_id": "X-1", "items": [
    {"index": 0, "type": "hotel", "nights": 1, "receipt": True, "amount": "40.00"},
    {"index": 0, "type": "hotel", "nights": 1, "receipt": True, "amount": "90.00"}]}
X1_ANSWER = answer([(0, "90.00", 7, Q_HOTEL), (0, "90.00", 7, Q_HOTEL)], "partially_approved", "180.00", "X-1")


class RepeatedIndexes(unittest.TestCase):
    def test_coverage_rejects_repeated_indexes(self) -> None:
        result = checks.check_coverage(X1_ANSWER, X1_CLAIM)
        self.assertFalse(result.passed)
        self.assertIn("repeated", result.detail)

    def test_decision_check_fails_when_allowed_exceeds_claimed(self) -> None:
        self.assertFalse(checks.check_decision(X1_ANSWER, X1_CLAIM).passed)
        for decision in ("approved", "partially_approved", "refer_to_treasurer"):
            with self.subTest(decision=decision):
                over = dict(APPROVE_ALL, decision=decision, total_allowed="300.00")
                self.assertFalse(checks.check_decision(over, CLAIM_NORMAL).passed)
        self.assertTrue(checks.check_decision(dict(APPROVE_ALL, decision="refer_to_treasurer"), CLAIM_NORMAL).passed)

    def test_checker_k5_rejects_repeated_indexes(self) -> None:
        data = new_dir()
        shutil.copy(DATA / "policy.md", data / "policy.md")
        (data / "x1.json").write_text(json.dumps(X1_CLAIM), encoding="utf-8")
        start = {"inputs": {"policy": {"name": "policy.md"}, "claim": {"name": "x1.json"}}}
        result = checker._check_answer(X1_ANSWER, data, start, True)
        self.assertFalse(result["passed"])
        self.assertIn("repeated item index", result["detail"])

    def test_x1_claim_never_reaches_the_model(self) -> None:
        model = FixtureModel([{"tool": "read_document", "input": {"name": "policy.md"}},
                              {"tool": "submit_answer", "input": X1_ANSWER}])
        report = workflow_run(model, X1_CLAIM, "policy.md", DATA)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(model._next, 0, "the model was called on an invalid claim")


# ---------------------------------------------------------------- SG-6
def claim_with(**item_changes: object) -> dict:
    claim = copy.deepcopy(CLAIM_NORMAL)
    claim["items"][1].update(item_changes)
    return claim


class ClaimValidation(unittest.TestCase):
    """SG-6: the claim is untrusted input and is validated before any model call."""

    BAD = {
        "nan": claim_with(amount="NaN"), "infinity": claim_with(amount="Infinity"),
        "letters": claim_with(amount="abc"), "negative": claim_with(amount="-5.00"),
        "number_not_string": claim_with(amount=31.5), "exponent": claim_with(amount="1E+3"),
        "trailing_newline": claim_with(amount="31.50\n"),                    # code review item 5
        "missing_amount": {**CLAIM_NORMAL, "items": [{k: v for k, v in i.items() if k != "amount"}
                                                     for i in CLAIM_NORMAL["items"]]},
        "missing_claim_id": {k: v for k, v in CLAIM_NORMAL.items() if k != "claim_id"},
        "items_not_list": {**CLAIM_NORMAL, "items": {"0": "84.00"}},
        "no_items": {**CLAIM_NORMAL, "items": []},
        "bool_index": claim_with(index=True), "negative_index": claim_with(index=-1),
        "repeated_index": claim_with(index=0), "not_an_object": ["RCL-2026-014"],
    }

    def test_valid_claims_have_no_problems(self) -> None:
        for path in sorted(DATA.glob("claim_*.json")):
            with self.subTest(claim=path.name):
                self.assertEqual(checks.claim_problems(json.loads(path.read_text("utf-8"))), [])

    def test_invalid_claims_are_blocked_before_any_model_call(self) -> None:
        for name, claim in self.BAD.items():
            with self.subTest(case=name):
                self.assertTrue(checks.claim_problems(claim))
                model = FixtureModel(load_case("normal")["turns"])
                report = workflow_run(model, claim, "policy.md", DATA)
                self.assertEqual(report["status"], "blocked")
                self.assertTrue(any(r.startswith("invalid claim") for r in report["reasons"]), report["reasons"])
                self.assertEqual(model._next, 0)

    def test_runner_closes_the_record_for_an_invalid_claim_file(self) -> None:
        data = new_dir()
        shutil.copy(DATA / "policy.md", data / "policy.md")
        (data / "claim_nan.json").write_text(json.dumps(claim_with(amount="NaN")), encoding="utf-8")
        (data / "claim_garbled.json").write_text("{not json", encoding="utf-8")
        for name in ("claim_nan.json", "claim_garbled.json"):
            with self.subTest(claim=name), mock.patch.object(runner, "DATA", data):
                runs = new_dir()
                result = runner.start(FixtureModel(load_case("normal")["turns"]), name, "policy.md", runs,
                                      label="bad")
                run_dir = Path(result["run_dir"])
                events = read_events(run_dir)
                self.assertEqual(result["status"], "blocked")
                self.assertEqual(events[-1]["type"], "run_end")
                self.assertEqual([e for e in events if e["type"] == "model_turn"], [])
                self.assertTrue((run_dir / "run.json").is_file() and (run_dir / "report.md").is_file())
                self.assertFalse((runs / "ledger.jsonl").exists())


# ---------------------------------------------------------------- SG-3
FAKE_KEY = "sk-test-FAKEKEY-not-a-real-key-0000\n"


class KeyHandling(unittest.TestCase):
    def test_key_is_stripped_before_use(self) -> None:
        sent: list[dict] = []

        def fake_post(url: str, body: dict, headers: dict, timeout_s: float) -> dict:
            sent.append(headers)
            return {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 1}}
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": FAKE_KEY}), \
                mock.patch.object(models, "_post_json", side_effect=fake_post):
            model = models.AnthropicModel()
            model.start("s", "t", [])
        self.assertEqual(model.api_key, FAKE_KEY.strip())
        self.assertEqual(sent[0]["x-api-key"], FAKE_KEY.strip())

    def test_rejected_header_raises_model_error_without_the_key(self) -> None:
        def no_network(*args: object, **kwargs: object) -> None:
            raise AssertionError("a socket connection was attempted")
        with mock.patch.object(socket, "create_connection", side_effect=no_network), \
                self.assertRaises(models.ModelError) as caught:
            models._post_json("http://127.0.0.1:9/v1/messages", {"x": 1}, {"x-api-key": FAKE_KEY}, 1.0)
        text = "".join(traceback.format_exception(caught.exception)) + repr(caught.exception)
        self.assertNotIn("FAKEKEY", text)
        self.assertNotIn(FAKE_KEY.strip(), text)


# ---------------------------------------------------------------- SG-1, SG-2
def hosted_env(cap: int) -> dict[str, str]:
    return {"ANTHROPIC_API_KEY": "test-not-a-key", "HANDBOOK_MAX_TOTAL_TOKENS": str(cap)}


class TokenCap(unittest.TestCase):
    def test_missing_usage_is_charged_a_conservative_estimate(self) -> None:     # SG-1
        silent = {"content": [{"type": "text", "text": "hi"}]}
        with mock.patch.dict("os.environ", hosted_env(20_000)), \
                mock.patch.object(models, "_post_json", return_value=silent) as post:
            model = models.AnthropicModel()
            turn = model.start("s", "t", [])
            self.assertGreater(turn.charged_tokens, 0)
            self.assertEqual(model.used_tokens, turn.charged_tokens)
            with self.assertRaises(models.ModelError):
                for _ in range(50):
                    model.reply("x", {"ok": True})
                    self.assertLessEqual(model.used_tokens, model.max_total_tokens)
            self.assertLess(post.call_count, 50)
            self.assertLessEqual(model.used_tokens, model.max_total_tokens)

    def test_a_call_that_could_pass_the_cap_is_not_sent(self) -> None:    # SG-2 (pre-call check)
        fake = {"content": [{"type": "text", "text": "hi"}], "usage": {"input_tokens": 600, "output_tokens": 500}}
        with mock.patch.dict("os.environ", hosted_env(4_000)), \
                mock.patch.object(models, "_post_json", return_value=fake) as post:
            model = models.AnthropicModel()
            model.start("s", "t", [])
            self.assertEqual(model.used_tokens, 1100)
            with self.assertRaises(models.ModelError):
                model.reply("x", {"ok": True})     # 1100 spent + worst case of this call > 4000
            self.assertEqual(post.call_count, 1)

    def test_spend_survives_resume(self) -> None:     # SG-2 (resume)
        tool = {"content": [{"type": "tool_use", "id": "tu1", "name": "read_document",
                             "input": {"name": "policy.md"}}],
                "usage": {"input_tokens": 20_000, "output_tokens": 10_000}}
        runs = new_dir()
        with mock.patch.dict("os.environ", hosted_env(1_000_000)), \
                mock.patch.object(models, "_post_json", return_value=tool):
            with self.assertRaises(SimulatedCrash):
                runner.start(models.AnthropicModel(), "claim_normal.json", "policy.md", runs, label="cap",
                             case_meta={"constructed": False}, crash_after_tools=1)
        run_dir = next(p for p in runs.iterdir() if p.is_dir())
        with mock.patch.dict("os.environ", hosted_env(31_000)), \
                mock.patch.object(models, "_post_json", return_value=tool) as post:
            model = models.AnthropicModel()
            result = runner.resume(model, run_dir)
        self.assertEqual(model.used_tokens, 30_000, "tokens spent before the crash were forgotten")
        self.assertEqual(post.call_count, 0)
        self.assertEqual(result["status"], "blocked")
        self.assertTrue(any("token cap" in r for r in result["reasons"]), result["reasons"])

    def test_hosted_trials_counts_charged_tokens(self) -> None:     # SG-1 (cumulative cap)
        run_dir = new_dir()
        write_events(run_dir, [
            {"seq": 1, "type": "model_turn", "usage": {"input_tokens": 10, "output_tokens": 5}, "charged_tokens": 15},
            {"seq": 2, "type": "model_turn", "usage": None, "charged_tokens": 3500},
            {"seq": 3, "type": "model_turn", "usage": {"input_tokens": 7}}])
        self.assertEqual(hosted_trials.run_tokens(run_dir), 15 + 3500 + 7)


if __name__ == "__main__":
    unittest.main()
