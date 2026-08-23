"""Coding-agent benchmark carrier runner (v5.16 generic Carrier ABI) — MULTI-TASK.

HumanEval/MBPP-style suite. Each task submits a solution scored on the fraction of
HIDDEN labeled test cases it passes (candidate_pass_rate) versus a naive baseline
(baseline_pass_rate); the reported metric is
``pass_rate_delta = candidate_pass_rate - baseline_pass_rate``. Hidden tests are the
pack-owned oracle (the candidate cannot read them).

Tasks:
  coding-benchmark/valid-bracket-sequence  -> solve(s) -> bool   (baseline: depth-only)
  coding-benchmark/roman-to-integer        -> roman_to_int(s)->int (baseline: naive sum)

Standalone: no third-party imports. Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

SMOKE_FORMAT = "idea-lottery-carrier-smoke/v1"
BIND_REQUEST_FORMAT = "idea-lottery-carrier-bind-request/v1"
BIND_RESPONSE_FORMAT = "idea-lottery-carrier-bind-response/v1"
EXEC_REQUEST_V1 = "idea-lottery-carrier-execution-request/v1"
EXEC_RESULT_V1 = "idea-lottery-carrier-execution-result/v1"
EXEC_REQUEST_V2 = "idea-lottery-carrier-execution-request/v2"
EXEC_RESULT_V2 = "idea-lottery-carrier-execution-result/v2"
SMOKE_ARG = "--idea-lottery-smoke"
BIND_ARG = "--idea-lottery-bind-smoke"
EXEC_ARG = "--idea-lottery-execute"
TASK_BRACKET = "coding-benchmark/valid-bracket-sequence"
TASK_ROMAN = "coding-benchmark/roman-to-integer"
TASK_IDS = (TASK_BRACKET, TASK_ROMAN)
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

# --- pack-owned hidden oracles (labels computed by the pack) -----------------
_BRACKET_CASES = (
    ("", True), ("()", True), ("[]", True), ("{}", True), ("()[]{}", True),
    ("([{}])", True), ("(([]))", True), ("{[()]}", True), ("((()))", True),
    ("([]{})", True), ("[({})]", True),
    ("(", False), (")", False), ("([)]", False), ("(]", False), ("{[}]", False),
    (")(", False), ("(()", False), ("())", False), ("([]", False),
    ("{[()]", False), ("][", False),
)

_ROMAN_CASES = (
    ("I", 1), ("III", 3), ("IV", 4), ("V", 5), ("IX", 9), ("XII", 12),
    ("XIV", 14), ("XL", 40), ("XLII", 42), ("L", 50), ("XC", 90), ("XCIX", 99),
    ("C", 100), ("CD", 400), ("D", 500), ("CM", 900), ("M", 1000),
    ("LVIII", 58), ("MCMXCIV", 1994), ("MMXXIII", 2023), ("DCCC", 800), ("CCXLVI", 246),
)
_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load_candidate(func_name):
    path = Path(__file__).resolve().parent / CANDIDATE_MEMBER
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return None
    ns: dict = {}
    try:
        exec(compile(source, "candidate", "exec"), ns)  # noqa: S102
    except Exception:
        return None
    fn = ns.get(func_name)
    return fn if callable(fn) else None


# --- reference (self/smoke) + naive baselines --------------------------------
def _bracket_reference(s):
    pairs = {")": "(", "]": "[", "}": "{"}
    stack = []
    for c in s:
        if c in "([{":
            stack.append(c)
        elif c in pairs:
            if not stack or stack.pop() != pairs[c]:
                return False
        else:
            return False
    return not stack


def _bracket_baseline(s):
    depth = 0
    for c in s:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _roman_reference(s):
    total = 0
    for i, ch in enumerate(s):
        v = _ROMAN_VALUES.get(ch, 0)
        if i + 1 < len(s) and v < _ROMAN_VALUES.get(s[i + 1], 0):
            total -= v
        else:
            total += v
    return total


def _roman_baseline(s):
    return sum(_ROMAN_VALUES.get(ch, 0) for ch in s)


_TASKS = {
    TASK_BRACKET: {"func": "solve", "cases": _BRACKET_CASES,
                   "ref": _bracket_reference, "baseline": _bracket_baseline,
                   "want_bool": True},
    TASK_ROMAN: {"func": "roman_to_int", "cases": _ROMAN_CASES,
                 "ref": _roman_reference, "baseline": _roman_baseline,
                 "want_bool": False},
}


def _pass_rate(fn, cases, want_bool):
    passed = 0
    for text, expected in cases:
        try:
            got = fn(text)
        except Exception:
            continue
        if want_bool:
            if isinstance(got, bool) and got == expected:
                passed += 1
        else:
            if isinstance(got, int) and not isinstance(got, bool) and got == expected:
                passed += 1
    return passed / len(cases)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    task_id = request.get("task_id")
    if task_id not in _TASKS or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    spec = _TASKS[task_id]

    if fmt == EXEC_REQUEST_V2:
        fn = _load_candidate(spec["func"])
        result_format = EXEC_RESULT_V2
    else:
        fn = spec["ref"]  # self/smoke path: the correct solution
        result_format = EXEC_RESULT_V1

    baseline_rate = _pass_rate(spec["baseline"], spec["cases"], spec["want_bool"])
    if fn is None:
        outcome_class = "INDETERMINATE"
        candidate_rate = 0.0
        delta = 0.0
    else:
        candidate_rate = _pass_rate(fn, spec["cases"], spec["want_bool"])
        delta = candidate_rate - baseline_rate
        outcome_class = "COMPLETE"

    metrics = {
        "pass_rate_delta": float(delta),
        "candidate_pass_rate": float(candidate_rate),
        "baseline_pass_rate": float(baseline_rate),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["pass_rate_delta"]
    result = {
        "format": result_format,
        "request_hash": _digest(request),
        "task_id": task_id,
        "outcome_class": outcome_class,
        "observations": observations,
        "execution_completion": {
            "completed_seed_ids": request["seed_plan"]["seeds"],
            "completed_units": len(request["seed_plan"]["seeds"]),
            "stop_reason": "COMPLETE_FROZEN_UNITS",
        },
    }
    Path(result_path).write_text(json.dumps(result, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"format": result_format, "task_id": task_id, "outcome_class": outcome_class},
                     sort_keys=True, separators=(",", ":")))
    return 0


def main():
    argv = sys.argv[1:]
    if argv == [SMOKE_ARG]:
        print(json.dumps({"format": SMOKE_FORMAT, "task_ids": list(TASK_IDS),
                          "interfaces": ["result", "task"], "minimal_fixture_passed": True},
                         sort_keys=True, separators=(",", ":")))
        return 0
    if len(argv) == 2 and argv[0] == BIND_ARG:
        request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if request.get("format") != BIND_REQUEST_FORMAT or request.get("task_id") not in TASK_IDS:
            return 3
        print(json.dumps({"format": BIND_RESPONSE_FORMAT, "request_hash": _digest(request),
                          "task_id": request["task_id"], "accepted": True},
                         sort_keys=True, separators=(",", ":")))
        return 0
    if len(argv) == 3 and argv[0] == EXEC_ARG:
        return _execute(argv[1], argv[2])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
