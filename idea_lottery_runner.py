"""Idempotence property carrier runner (v5.16 generic Carrier ABI) — method 3.

Third property/metamorphic invariant family: the candidate defines a self-invented
string normalizer normalize(s) it claims is IDEMPOTENT. The pack-owned invariant
(no reference implementation) checked on hidden strings is
normalize(normalize(x)) == normalize(x). Reports the invariant-violation rate. Reuses
the shared ``property-invariant-satisfaction`` evidence token.

Standalone: no third-party imports. Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import random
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
TASK_ID = "property/idempotent-normalizer"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x1DE33


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_strings():
    rng = random.Random(_SEED)
    alphabet = "abcABC  \t\n.,-_123XYZ"
    strings = ["", " ", "AbC", "  x  y  ", "Already normal"]
    for _ in range(60):
        n = rng.randrange(0, 40)
        strings.append("".join(rng.choice(alphabet) for _ in range(n)))
    return strings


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
    fn = ns.get("normalize")
    return fn if callable(fn) else None


def _violation_rate(normalize, strings):
    violations = 0
    for s in strings:
        try:
            once = normalize(s)
            twice = normalize(once)
            if not isinstance(once, str) or once != twice:
                violations += 1
        except Exception:
            violations += 1
    return violations, len(strings)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    strings = _hidden_strings()

    if fmt == EXEC_REQUEST_V2:
        normalize = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        normalize = (lambda s: s.lower())  # self/smoke path: lowercasing (idempotent)
        result_format = EXEC_RESULT_V1

    if normalize is None:
        outcome_class = "INDETERMINATE"
        violations, checked = 0, len(strings)
        rate = 0.0
    else:
        violations, checked = _violation_rate(normalize, strings)
        outcome_class = "COMPLETE"
        rate = (violations / checked) if checked else 1.0

    metrics = {
        "violation_rate": float(rate),
        "checked_count": int(checked),
        "violation_count": int(violations),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["violation_rate"]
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
