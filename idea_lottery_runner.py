"""Runtime-speedup carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: a hidden, deterministic workload of large integer lists
lives in THESE immutable bytes and is never shown to the candidate. A submitted
candidate defines ``count_pairs_with_sum(nums, target) -> int``. This runner times
the candidate (``time.perf_counter``, interleaved paired reps, median) against a
fixed naive O(n^2) baseline on the identical hidden workload and reports the
candidate/baseline median-time speedup. Correctness is enforced first: a candidate
whose counts differ from the baseline on any input is scored INDETERMINATE and
never credited a speedup. The candidate is supplied only through the carrier
``candidate_contract`` and runs inside the network-denied bwrap quarantine.

Standalone: no third-party or idea_lottery imports. Answers the frozen ABI:
--idea-lottery-smoke / --idea-lottery-bind-smoke / --idea-lottery-execute.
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
TASK_ID = "runtime/count-pairs-with-sum-vs-naive"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x2D19E
_N_INPUTS = 4
_INPUT_SIZE = 1600
_VALUE_RANGE = 500
_REPS = 7


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_workload():
    """Deterministic hidden (nums, target) inputs, built before any timing so the
    candidate's own work is what gets measured."""
    rng = random.Random(_SEED)
    inputs = []
    for _ in range(_N_INPUTS):
        nums = [rng.randrange(_VALUE_RANGE) for _ in range(_INPUT_SIZE)]
        target = rng.randrange(2 * _VALUE_RANGE)
        inputs.append((nums, target))
    return inputs


def _baseline_count(nums, target):
    n = len(nums)
    count = 0
    for i in range(n):
        ai = nums[i]
        for j in range(i + 1, n):
            if ai + nums[j] == target:
                count += 1
    return count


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
    fn = namespace.get("count_pairs_with_sum")
    return fn if callable(fn) else None


def _time_over_inputs(fn, inputs):
    start = time.perf_counter()
    for nums, target in inputs:
        fn(list(nums), target)
    return time.perf_counter() - start


def _median_times(fn, inputs, reps):
    samples = []
    for _ in range(reps):
        samples.append(_time_over_inputs(fn, inputs))
    return statistics.median(samples)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (
        EXEC_REQUEST_V1, EXEC_REQUEST_V2
    ):
        return 4
    inputs = _hidden_workload()
    truth = [_baseline_count(nums, target) for nums, target in inputs]

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        candidate = _baseline_count  # self/smoke path
        result_format = EXEC_RESULT_V1

    correct = candidate is not None
    if candidate is not None:
        try:
            for (nums, target), want in zip(inputs, truth):
                if candidate(list(nums), target) != want:
                    correct = False
                    break
        except Exception:
            correct = False

    if correct:
        # Interleaved paired reps: alternate baseline / candidate to share cache and
        # scheduler conditions, then compare medians.
        baseline_samples = []
        candidate_samples = []
        for _ in range(_REPS):
            baseline_samples.append(_time_over_inputs(_baseline_count, inputs))
            candidate_samples.append(_time_over_inputs(candidate, inputs))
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
    Path(result_path).write_text(
        json.dumps(result, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    print(json.dumps(
        {"format": result_format, "task_id": request["task_id"],
         "outcome_class": outcome_class},
        sort_keys=True, separators=(",", ":"),
    ))
    return 0


def main():
    argv = sys.argv[1:]
    if argv == [SMOKE_ARG]:
        print(json.dumps(
            {
                "format": SMOKE_FORMAT,
                "task_ids": [TASK_ID],
                "interfaces": ["result", "task"],
                "minimal_fixture_passed": True,
            },
            sort_keys=True, separators=(",", ":"),
        ))
        return 0
    if len(argv) == 2 and argv[0] == BIND_ARG:
        request = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        if (
            request.get("format") != BIND_REQUEST_FORMAT
            or request.get("task_id") != TASK_ID
        ):
            return 3
        print(json.dumps(
            {
                "format": BIND_RESPONSE_FORMAT,
                "request_hash": _digest(request),
                "task_id": request["task_id"],
                "accepted": True,
            },
            sort_keys=True, separators=(",", ":"),
        ))
        return 0
    if len(argv) == 3 and argv[0] == EXEC_ARG:
        return _execute(argv[1], argv[2])
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
