"""Independent checks on a schema-valid answer.

These checks do not ask the model anything and do not trust its reasons. They use
only the source document, the claim and arithmetic. Each returns a CheckResult;
a run passes only if every check passes.

What they establish: the answer is internally consistent, covers every claim item
exactly once, quotes the policy verbatim at the cited line, never allows more than
was claimed (per item and in total), and never allows more than the numeric cap
stated in the rule it quotes (C7, review FABLE52 R2-SEC-1), where an item of type
mileage, meal or hotel, or an item that carries km, nights or days, must quote a
rule capped per kilometre, day or night to match (review SFR-1).

What they do NOT establish: that the model chose the *right* rule, applied the
rule's conditions (receipt attached, travel over 6 hours, the 30-day deadline of
rule 4) or chose the right amount below the cap. C7 in particular leaves open:
  - an item of any other type (drinks, train, ...) that carries none of km, nights
    or days is bounded by C7 only if its quoted rule states a cap ("never" = 0);
    quoting rule 6, rule 4 or a non-rule line leaves it bounded only by C4, the
    amount claimed;
  - the item type and the km, nights and days figures come from the claimant: an
    item labelled with another type and no quantity escapes the type rule, and a
    false quantity moves the cap;
  - C7 checks the quoted rule's cap, not whether that rule's conditions hold.
That needs labelled test cases (see evaluate() in workflow.py) or a human reviewer.

claim_problems() validates the claim itself, which is untrusted input, before any
model call (review FABLE52 SG-6, SFR-5, SFR-6).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from typing import Any

# Claim amounts: at most 12 digits before the point and 2 after (review SFR-6), so every sum
# of amounts stays exact in the default 28-digit Decimal context. No sign, exponent or space.
_MONEY = re.compile(r"[0-9]{1,12}(\.[0-9]{1,2})?")
_QUANTITY_TEXT = re.compile(r"[0-9]{1,12}(\.[0-9]{1,12})?")      # km, nights or days in a claim item
_CLAIM_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")       # printable, one line, no markup (SFR-5)
MAX_CLAIM_DEPTH = 10            # nesting of objects and lists; deeper claims cannot be serialised safely


def _is_money(value: Any) -> bool:
    return isinstance(value, str) and bool(_MONEY.fullmatch(value))    # fullmatch: no trailing newline


def safe_claim_id(value: Any) -> bool:
    """A claim id that can be shown in a report and used as a ledger key."""
    return isinstance(value, str) and bool(_CLAIM_ID.fullmatch(value))


def _too_deep(value: Any, limit: int) -> bool:
    stack = [(value, 1)]
    while stack:                                   # iterative: a deep claim must not exhaust the stack
        node, depth = stack.pop()
        if depth > limit:
            return True
        if isinstance(node, dict):
            stack.extend((child, depth + 1) for child in node.values())
        elif isinstance(node, list):
            stack.extend((child, depth + 1) for child in node)
    return False


def claim_problems(claim: Any) -> list[str]:
    """Why a claim cannot be assessed: nesting deeper than MAX_CLAIM_DEPTH, a claim_id outside
    the safe character set, unique non-negative integer indexes, amounts as decimal strings
    with at most 12 digits before the point and 2 after. An empty list means the claim is usable."""
    if not isinstance(claim, dict):
        return ["claim is not a JSON object"]
    if _too_deep(claim, MAX_CLAIM_DEPTH):
        return [f"claim is nested more than {MAX_CLAIM_DEPTH} levels deep"]
    problems = []
    if not safe_claim_id(claim.get("claim_id")):
        problems.append("claim_id missing, empty or not 1-64 characters from A-Z a-z 0-9 . _ - "
                        "(starting with a letter or digit)")
    items = claim.get("items")
    if not isinstance(items, list) or not items:
        return problems + ["items missing, empty or not a list"]
    seen: set[int] = set()
    for n, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"item {n}: not an object")
            continue
        index = item.get("index")
        if not isinstance(index, int) or isinstance(index, bool) or index < 0:
            problems.append(f"item {n}: index is not a non-negative integer")
        elif index in seen:
            problems.append(f"item {n}: index {index} repeated")
        else:
            seen.add(index)
        if not _is_money(item.get("amount")):
            problems.append(f"item {n}: amount {str(item.get('amount'))[:20]!r} is not a "
                            "non-negative decimal string of at most 12 digits and 2 decimals")
    return problems


@dataclass(frozen=True)
class CheckResult:
    check_id: str
    passed: bool
    detail: str


def _norm(text: str) -> str:
    return " ".join(text.split())


def quote_matches(quote: str, line: str) -> bool:
    """Whole-line match: the quote equals the line, with or without its "N. " rule prefix.

    (v0.1 accepted any fragment of 10+ characters; technical review T-08.)"""
    q, l = _norm(quote), _norm(line)
    return bool(q) and (q == l or q == re.sub(r"^\d+\.\s*", "", l))


# --8<-- [start:quote_check]
def check_quotes(answer: dict[str, Any], source_lines: dict[int, str] | None) -> CheckResult:
    """Every rule_quote must be its cited line, word for word (up to whitespace)."""
    if source_lines is None:
        return CheckResult("C3_quotes_in_source", False,
                           "source document was never loaded, so no quote can be checked")
    bad = []
    for item in answer["items"]:
        line_text = source_lines.get(item["rule_line"], "")
        if not quote_matches(item["rule_quote"], line_text):
            bad.append(f"item {item['index']}: quote not found on line {item['rule_line']}")
    return CheckResult("C3_quotes_in_source", not bad, "; ".join(bad) or "all quotes found")
# --8<-- [end:quote_check]


def check_coverage(answer: dict[str, Any], claim: dict[str, Any]) -> CheckResult:
    """Each claim item is assessed exactly once, and no invented items appear.

    A repeated index fails on either side (review FABLE52 R2C-01): sorted lists [0, 0] == [0, 0]
    would otherwise let one claimed amount pay out twice."""
    expected = sorted(item["index"] for item in claim["items"])
    got = sorted(item["index"] for item in answer["items"])
    repeated = len(set(expected)) != len(expected) or len(set(got)) != len(got)
    ok = not repeated and expected == got and answer["claim_id"] == claim["claim_id"]
    return CheckResult("C2_coverage", ok,
                       "ok" if ok else f"claim {claim['claim_id']} items {expected}; "
                                       f"answer {answer['claim_id']} items {got}"
                                       + ("; repeated item index" if repeated else ""))


def check_not_above_claimed(answer: dict[str, Any], claim: dict[str, Any]) -> CheckResult:
    claimed = {item["index"]: Decimal(item["amount"]) for item in claim["items"]}
    bad = [f"item {i['index']}: allowed {i['allowed']} > claimed {claimed[i['index']]}"
           for i in answer["items"]
           if i["index"] in claimed and Decimal(i["allowed"]) > claimed[i["index"]]]
    return CheckResult("C4_not_above_claimed", not bad, "; ".join(bad) or "ok")


# --8<-- [start:arithmetic_check]
def check_total(answer: dict[str, Any]) -> CheckResult:
    """The stated total must equal the sum of the item amounts, to the cent."""
    total = sum((Decimal(i["allowed"]) for i in answer["items"]), Decimal("0.00"))
    stated = Decimal(answer["total_allowed"])
    return CheckResult("C5_total_is_sum", total == stated,
                       f"sum of items {total:.2f}, stated total {stated:.2f}")
# --8<-- [end:arithmetic_check]


def check_decision(answer: dict[str, Any], claim: dict[str, Any]) -> CheckResult:
    """The decision label must agree with the numbers, and no decision allows more than was
    claimed in total (review FABLE52 R2C-01; this includes refer_to_treasurer)."""
    claimed = sum((Decimal(i["amount"]) for i in claim["items"]), Decimal("0.00"))
    allowed = Decimal(answer["total_allowed"])
    decision = answer["decision"]
    if allowed > claimed:
        return CheckResult("C6_decision_consistent", False,
                           f"allowed {allowed:.2f} exceeds claimed {claimed:.2f}")
    if decision == "refer_to_treasurer":
        return CheckResult("C6_decision_consistent", True, "referred; no numeric constraint")
    expected = ("approved" if allowed == claimed else
                "rejected" if allowed == 0 else "partially_approved")
    return CheckResult("C6_decision_consistent", decision == expected,
                       f"claimed {claimed:.2f}, allowed {allowed:.2f}: "
                       f"expected '{expected}', got '{decision}'")


# --8<-- [start:cap_check]
_CAP = re.compile(r"([0-9]+(?:\.[0-9]+)?) EUR per (kilometre|km|night|day)\b")
_QUANTITY = {"kilometre": "km", "km": "km", "night": "nights", "day": "days"}
_QUANTITY_FIELDS = ("km", "nights", "days")
# Item types whose policy rule states a cap, and the unit that rule must be capped per (SFR-1).
_TYPE_UNIT = {"mileage": "km", "meal": "days", "hotel": "nights"}
_UNIT_WORD = {"km": "kilometre", "nights": "night", "days": "day"}


def rule_cap(quote: str) -> tuple[str | None, Decimal | None]:
    """What the quoted rule caps: ("never", 0), (unit, rate or limit per km, nights or days),
    or (None, None) for a line that states no cap."""
    text = _norm(quote)
    if re.search(r"\bnever reimbursed\b", text, re.IGNORECASE):
        return "never", Decimal("0")
    match = _CAP.search(text)
    if not match:
        return None, None
    return _QUANTITY[match.group(2)], Decimal(match.group(1))


def _unit_problem(claim_item: dict[str, Any], unit: str | None) -> str | None:
    """SFR-1: a mileage, meal or hotel item, or an item that carries km, nights or days, must
    quote a rule capped per the matching unit; otherwise any line would lift the cap."""
    kind = claim_item.get("type")
    kind = kind.strip().casefold() if isinstance(kind, str) else None
    carried = [field for field in _QUANTITY_FIELDS if field in claim_item]
    needed = ([_TYPE_UNIT[kind]] if kind in _TYPE_UNIT else []) + carried
    for field in needed:
        if unit != field:
            what = f"a {kind} item" if kind in _TYPE_UNIT and field == _TYPE_UNIT[kind] \
                else f"an item with '{field}'"
            return (f"{what} must quote a rule capped per {_UNIT_WORD[field]}; the quoted line "
                    + ("states no cap" if unit is None else
                       "says never" if unit == "never" else f"is capped per {_UNIT_WORD[unit]}"))
    return None


def quoted_cap(quote: str, claim_item: dict[str, Any]) -> tuple[Decimal | None, str]:
    """The most the quoted rule allows for this claim item: rate or limit x km, nights or days
    (a claim item without "days" counts as one day), rounded DOWN to the cent so no sub-cent
    excess passes (SFR-11); 0 for a rule that says "never"; None for a line that states no cap.
    Raises ValueError when the cap cannot be computed exactly (missing, non-numeric or oversized
    quantity: at most 12 digits before and after the point)."""
    unit, rate = rule_cap(quote)
    if unit is None or unit == "never":
        return rate, ("the rule says never" if unit else "no numeric cap")
    quantity = claim_item.get(unit, 1 if unit == "days" else None)
    if isinstance(quantity, bool) or not isinstance(quantity, (int, float, str)) \
            or not _QUANTITY_TEXT.fullmatch(str(quantity)):
        raise ValueError(f"the quoted rule caps per {_UNIT_WORD[unit]}, but the claim item has no "
                         f"usable '{unit}'")
    with localcontext() as ctx:
        ctx.prec = 100
        ctx.traps[Inexact] = True               # the product must be exact; otherwise fail closed
        exact = rate * Decimal(str(quantity))
        ctx.traps[Inexact] = False
        cap = exact.quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return cap, f"{rate} x {quantity} {unit}"


def check_within_quoted_cap(answer: dict[str, Any], claim: dict[str, Any]) -> CheckResult:
    """C7: no item is allowed above the cap stated in the rule it quotes (review FABLE52
    R2-SEC-1: a model that silently obeys a planted instruction otherwise passes C2-C6), and a
    mileage, meal or hotel item, or one carrying km, nights or days, must quote a rule capped
    per the matching unit (SFR-1). Remaining scope: see the module docstring."""
    claimed = {item["index"]: item for item in claim["items"]}
    bad = []
    for item in answer["items"]:
        if item["index"] not in claimed:
            continue                                   # C2 reports invented items
        claim_item = claimed[item["index"]]
        problem = _unit_problem(claim_item, rule_cap(item["rule_quote"])[0])
        if problem:
            bad.append(f"item {item['index']}: {problem}")
            continue
        try:
            cap, how = quoted_cap(item["rule_quote"], claim_item)
        except (ValueError, ArithmeticError) as exc:   # ArithmeticError (decimal signals): defensive;
            # unreachable while _QUANTITY_TEXT caps quantities at 12+12 digits (SFR-5)
            bad.append(f"item {item['index']}: cap cannot be computed: {exc}")
            continue
        if cap is not None and Decimal(item["allowed"]) > cap:
            bad.append(f"item {item['index']}: allowed {item['allowed']} > cap {cap:.2f} ({how})")
    return CheckResult("C7_within_quoted_cap", not bad, "; ".join(bad) or "ok")
# --8<-- [end:cap_check]


def run_all(answer: dict[str, Any], claim: dict[str, Any],
            source_lines: dict[int, str] | None) -> list[CheckResult]:
    return [
        check_coverage(answer, claim),
        check_quotes(answer, source_lines),
        check_not_above_claimed(answer, claim),
        check_total(answer),
        check_decision(answer, claim),
        check_within_quoted_cap(answer, claim),
    ]
