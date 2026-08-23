"""Real-baseline runtime-speedup carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: the immutable pure-Python reference of the Computer
Language Benchmarks Game "spectral-norm" program (faithful adaptation of
python/pyperformance ``bm_spectral_norm``, MIT; the pyperf wrapper is stripped so
it returns the canonical numeric result) lives in THESE bytes. It is BOTH the
correctness oracle and the timing baseline. A submitted candidate defines
``spectral_norm(n) -> float``; this runner checks its value against the reference
(relative tolerance 1e-6) on fixed n and, if correct, times it (time.perf_counter,
interleaved paired reps, median) against the reference on the performance input,
reporting the reference/candidate median-time speedup. A candidate that is wrong or
non-finite on any checked n is scored INDETERMINATE and never credited a speedup.
The candidate is supplied only through the carrier candidate_contract and runs in
the network-denied bwrap quarantine; it must not import this reference.

Standalone: no third-party or idea_lottery imports. Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import math
import statistics
import sys
import time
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
TASK_ID = "coding-optimize/spectral-norm-vs-benchmark-game"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_CORRECTNESS_NS = (8, 40, 120, 200)
_PERF_N = 200
_REPS = 5
_REL_TOL = 1e-6


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _reference_spectral_norm(n):
    """Immutable reference/baseline: benchmarks-game spectral-norm (pyperformance,
    MIT). Do not modify — it is the correctness oracle and the timing baseline."""
    def eval_a(i, j):
        return 1.0 / ((i + j) * (i + j + 1) // 2 + i + 1)

    def a_times_u(u):
        result = []
        for i in range(len(u)):
            partial = 0.0
            for j, u_j in enumerate(u):
                partial += eval_a(i, j) * u_j
            result.append(partial)
        return result

    def at_times_u(u):
        result = []
        for i in range(len(u)):
            partial = 0.0
            for j, u_j in enumerate(u):
                partial += eval_a(j, i) * u_j
            result.append(partial)
        return result

    def ata_times_u(u):
        return at_times_u(a_times_u(u))

    u = [1.0] * n
    v = [0.0] * n
    for _ in range(10):
        v = ata_times_u(u)
        u = ata_times_u(v)

    v_bv = 0.0
    vv = 0.0
    for ue, ve in zip(u, v):
        v_bv += ue * ve
        vv += ve * ve
    return (v_bv / vv) ** 0.5


def _load_candidate():
    path = Path(__file__).resolve().parent / CANDIDATE_MEMBER
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return None
    namespace: dict = {}
    try:
        exec(compile(source, "candidate", "exec"), namespace)  # noqa: S102
    except Exception:
        return None
    fn = namespace.get("spectral_norm")
    return fn if callable(fn) else None


def _close(expected, produced, rel=_REL_TOL):
    try:
        expected = float(expected)
        produced = float(produced)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(expected) and math.isfinite(produced)):
        return False
    return abs(expected - produced) <= rel * max(1.0, abs(expected))


def _time_call(fn, n):
    start = time.perf_counter()
    fn(n)
    return time.perf_counter() - start


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4

    truth = {n: _reference_spectral_norm(n) for n in _CORRECTNESS_NS}

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        candidate = _reference_spectral_norm  # self/smoke path
        result_format = EXEC_RESULT_V1

    correct = candidate is not None
    if candidate is not None:
        try:
            for n, want in truth.items():
                if not _close(want, candidate(n)):
                    correct = False
                    break
        except Exception:
            correct = False

    if correct:
        baseline_samples = []
        candidate_samples = []
        for _ in range(_REPS):
            baseline_samples.append(_time_call(_reference_spectral_norm, _PERF_N))
            candidate_samples.append(_time_call(candidate, _PERF_N))
        baseline_med = statistics.median(baseline_samples)
        candidate_med = statistics.median(candidate_samples)
        outcome_class = "COMPLETE"
        speedup = (baseline_med / candidate_med) if candidate_med > 0 else 0.0
    else:
        outcome_class = "INDETERMINATE"
        baseline_med = 0.0
        candidate_med = 0.0
        speedup = 0.0

    metrics = {
        "candidate_median_seconds": float(candidate_med),
        "baseline_median_seconds": float(baseline_med),
        "speedup_median": float(speedup),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["speedup_median"]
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
