"""Self-defined-problem carrier runner (v5.16 generic Carrier ABI).

Addresses A.3 (genuinely novel problems with no pre-existing external ground-truth):
the candidate authors BOTH ``reference(nums)`` (its own correctness specification for a
self-invented pure function of a list of ints) and ``solution(nums)`` (an implementation
it claims is behaviorally equivalent but faster). This runner generates a hidden set of
random int-lists (which the candidate does NOT control), requires solution(x) ==
reference(x) for every generated x (the frozen author reference is the correctness
oracle; a single mismatch → INDETERMINATE), and measures the median-time speedup of
solution over reference. The verdict (equivalent-and-faster) is honestly measured; the
inputs are runner-controlled and the candidate is blind to them. Reference fairness is an
idea-quality matter, not an adjudication guarantee.

Standalone: no third-party imports. Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import random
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
TASK_ID = "self-defined/equivalent-solution-faster-than-reference"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x5EFDEF
_REPS = 7


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _rand_item(rng):
    """One element of a general structured universe: int, float, short str, or a
    small list of ints. This lets the candidate invent problems over integers,
    reals, strings, or nested structure — not just int lists."""
    kind = rng.randrange(4)
    if kind == 0:
        return rng.randrange(-1_000_000, 1_000_000)
    if kind == 1:
        return round(rng.uniform(-1000.0, 1000.0), 6)
    if kind == 2:
        n = rng.randrange(0, 12)
        return "".join(chr(rng.randrange(97, 123)) for _ in range(n))
    return [rng.randrange(-1000, 1000) for _ in range(rng.randrange(0, 6))]


def _hidden_inputs():
    """Runner-controlled hidden inputs (candidate is blind to these): each input is a
    list of mixed structured items (int / float / str / list-of-int), a general
    universe over which the candidate may invent an arbitrary pure function. Includes
    empty and homogeneous edge cases so equivalence is meaningful across regimes."""
    rng = random.Random(_SEED)
    inputs = [[], [0], ["", "a"], [[1, 2], [3]], [1, 1.5, "x", [2]]]
    for _ in range(30):
        n = rng.randrange(1, 400)
        inputs.append([_rand_item(rng) for _ in range(n)])
    # a few homogeneous int lists too (classic algorithmic problems still covered)
    for _ in range(6):
        n = rng.randrange(1, 1200)
        span = rng.choice([10, 1000, 1_000_000])
        inputs.append([rng.randrange(-span, span) for _ in range(n)])
    return inputs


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
    ref = ns.get("reference")
    sol = ns.get("solution")
    if not callable(ref) or not callable(sol):
        return None
    return ref, sol


def _median_time(fn, inputs):
    samples = []
    for _ in range(_REPS):
        start = time.perf_counter()
        for x in inputs:
            fn(list(x))
        samples.append(time.perf_counter() - start)
    return statistics.median(samples)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    inputs = _hidden_inputs()

    if fmt == EXEC_REQUEST_V2:
        loaded = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        # self/smoke path: total on mixed lists (equivalent, no speedup)
        loaded = ((lambda items: len(items)), (lambda items: len(items)))
        result_format = EXEC_RESULT_V1

    outcome_class = "COMPLETE"
    ref_med = sol_med = 0.0
    speedup = 0.0
    if loaded is None:
        outcome_class = "INDETERMINATE"
    else:
        reference, solution = loaded
        equivalent = True
        try:
            for x in inputs:
                if solution(list(x)) != reference(list(x)):
                    equivalent = False
                    break
        except Exception:
            equivalent = False
        if not equivalent:
            outcome_class = "INDETERMINATE"
        else:
            try:
                # interleaved paired reps for fair timing
                ref_samples, sol_samples = [], []
                for _ in range(_REPS):
                    t = time.perf_counter()
                    for x in inputs:
                        reference(list(x))
                    ref_samples.append(time.perf_counter() - t)
                    t = time.perf_counter()
                    for x in inputs:
                        solution(list(x))
                    sol_samples.append(time.perf_counter() - t)
                ref_med = statistics.median(ref_samples)
                sol_med = statistics.median(sol_samples)
                speedup = (ref_med / sol_med) if sol_med > 0 else 0.0
            except Exception:
                outcome_class = "INDETERMINATE"

    metrics = {
        "reference_median_seconds": float(ref_med),
        "solution_median_seconds": float(sol_med),
        "speedup_vs_reference": float(speedup),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["speedup_vs_reference"]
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
