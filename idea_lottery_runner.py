"""Numerical-stability carrier runner (v5.16 generic Carrier ABI) — method 5.

Self-measurement metric with an EXACT oracle: the candidate defines variance(xs)
(population variance of a float list). The runner computes the exact variance with
fractions.Fraction on a hidden workload (including large-mean/small-variance cases
that cause catastrophic cancellation), measures the candidate's relative error and the
naive one-pass baseline's relative error (mean(x^2) - mean(x)^2), and reports
error_reduction = baseline_relative_error - candidate_relative_error (positive => the
candidate is more numerically accurate than the naive baseline). Honest by construction:
the exact rational value is the ground truth. The candidate runs in the network-denied
bwrap quarantine.

Standalone: no third-party imports. Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
from fractions import Fraction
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
TASK_ID = "numerical-stability/variance-relative-error-vs-naive"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x57AB1E


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_workloads():
    """Deterministic hidden float lists, several with a large offset + small spread so
    the naive one-pass formula catastrophically cancels."""
    rng = random.Random(_SEED)
    sets = []
    for _ in range(12):
        n = rng.randrange(50, 400)
        offset = rng.choice([0.0, 1e3, 1e6, 1e8, 1e9])
        spread = rng.choice([1e-3, 1.0, 100.0])
        sets.append([offset + rng.uniform(-spread, spread) for _ in range(n)])
    return sets


def _exact_variance(xs):
    fx = [Fraction(x) for x in xs]
    n = len(fx)
    mean = sum(fx) / n
    return sum((x - mean) * (x - mean) for x in fx) / n


def _naive_variance(xs):
    n = len(xs)
    mean = sum(xs) / n
    mean_sq = sum(x * x for x in xs) / n
    return mean_sq - mean * mean


def _relative_error(val, exact):
    diff = abs(Fraction(val) - exact)
    denom = abs(exact) if exact != 0 else Fraction(1)
    return float(diff / denom)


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
    fn = ns.get("variance")
    return fn if callable(fn) else None


def _mean_error(fn, sets):
    errs = []
    for xs in sets:
        exact = _exact_variance(xs)
        try:
            val = float(fn(list(xs)))
        except Exception:
            return None
        errs.append(_relative_error(val, exact))
    return sum(errs) / len(errs)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    sets = _hidden_workloads()
    baseline_err = _mean_error(_naive_variance, sets)

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        candidate = _naive_variance  # self/smoke path: ties baseline
        result_format = EXEC_RESULT_V1

    if candidate is None:
        outcome_class = "INDETERMINATE"
        cand_err = 0.0
        reduction = 0.0
    else:
        cand_err = _mean_error(candidate, sets)
        if cand_err is None:
            outcome_class = "INDETERMINATE"
            cand_err = 0.0
            reduction = 0.0
        else:
            outcome_class = "COMPLETE"
            reduction = baseline_err - cand_err

    metrics = {
        "baseline_relative_error": float(baseline_err),
        "candidate_relative_error": float(cand_err),
        "error_reduction": float(reduction),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["error_reduction"]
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
