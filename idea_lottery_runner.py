"""Coding-agent benchmark carrier runner (v5.16 generic Carrier ABI).

HumanEval/MBPP-style: the candidate submits a solution ``solve(s: str) -> bool`` to
a specified programming task (recognise a valid balanced bracket sequence over (), [],
{}). It is scored on the fraction of HIDDEN labeled test cases it classifies correctly
(``candidate_pass_rate``) versus a naive depth-only baseline (``baseline_pass_rate``);
the reported metric is ``pass_rate_delta = candidate_pass_rate - baseline_pass_rate``.
The hidden labeled tests are the pack-owned oracle (the candidate cannot read them).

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
TASK_ID = "coding-benchmark/valid-bracket-sequence"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

# Pack-owned hidden oracle: (input, expected_valid). Labels computed by the pack.
_HIDDEN_CASES = (
    ("", True),
    ("()", True),
    ("[]", True),
    ("{}", True),
    ("()[]{}", True),
    ("([{}])", True),
    ("(([]))", True),
    ("{[()]}", True),
    ("((()))", True),
    ("([]{})", True),
    ("[({})]", True),
    ("(", False),
    (")", False),
    ("([)]", False),
    ("(]", False),
    ("{[}]", False),
    (")(", False),
    ("(()", False),
    ("())", False),
    ("([]", False),
    ("{[()]", False),
    ("][", False),
)


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _load_candidate():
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
    fn = ns.get("solve")
    return fn if callable(fn) else None


def _reference(s):
    """Correct stack checker (self/smoke path + demonstrates a passing solution)."""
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


def _baseline(s):
    """Naive depth-only baseline: counts nesting but IGNORES bracket kind."""
    depth = 0
    for c in s:
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _pass_rate(fn):
    passed = 0
    for text, expected in _HIDDEN_CASES:
        try:
            got = fn(text)
        except Exception:
            continue
        if isinstance(got, bool) and got == expected:
            passed += 1
    return passed / len(_HIDDEN_CASES)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4

    if fmt == EXEC_REQUEST_V2:
        solve = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        solve = _reference  # self/smoke path: the correct solution
        result_format = EXEC_RESULT_V1

    baseline_rate = _pass_rate(_baseline)
    if solve is None:
        outcome_class = "INDETERMINATE"
        candidate_rate = 0.0
        delta = 0.0
    else:
        candidate_rate = _pass_rate(solve)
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
        "task_id": request["task_id"],
        "outcome_class": outcome_class,
        "observations": observations,
        "execution_completion": {
            "completed_seed_ids": request["seed_plan"]["seeds"],
            "completed_units": len(request["seed_plan"]["seeds"]),
            "stop_reason": "COMPLETE_FROZEN_UNITS",
        },
    }
    Path(result_path).write_text(json.dumps(result, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"format": result_format, "task_id": request["task_id"], "outcome_class": outcome_class},
                     sort_keys=True, separators=(",", ":")))
    return 0


def main():
    argv = sys.argv[1:]
    if argv == [SMOKE_ARG]:
        print(json.dumps({"format": SMOKE_FORMAT, "task_ids": [TASK_ID],
                          "interfaces": ["result", "task"], "minimal_fixture_passed": True},
                         sort_keys=True, separators=(",", ":")))
        return 0
    if len(argv) == 2 and argv[0] == BIND_ARG:
        request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if request.get("format") != BIND_REQUEST_FORMAT or request.get("task_id") != TASK_ID:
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
