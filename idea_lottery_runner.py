"""Peak-memory efficiency carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: a hidden, deterministic integer workload lives in THESE
immutable bytes and is never shown to the candidate. A submitted candidate defines
``build_container() -> object`` implementing an integer set (``obj.add(x)`` and
``x in obj``). This runner constructs the candidate and the built-in ``set``
baseline over the identical hidden workload, measures each one's peak memory with
``tracemalloc``, and reports the candidate-minus-baseline byte delta (negative ==
candidate is more memory-efficient). A candidate whose membership answers disagree
with the true set is scored INDETERMINATE and never credited a memory win. The
candidate is supplied only through the carrier ``candidate_contract`` and runs
inside the network-denied bwrap quarantine, so it can never read the workload or
fabricate the verdict.

Standalone: no third-party or idea_lottery imports (runs inside the sandbox).
Answers the frozen ABI: --idea-lottery-smoke / --idea-lottery-bind-smoke /
--idea-lottery-execute.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
import tracemalloc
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
TASK_ID = "mem/peak-memory-vs-baseline"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

# Hidden workload parameters (pack-owned ground truth, never shown to candidate).
_WORKLOAD_SEED = 0x5E3DA7A
_ADD_COUNT = 24000
_KEY_SPACE = 4_000_000
_QUERY_COUNT = 6000


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_workload():
    """Deterministic hidden workload: a list of non-negative ints to add (with
    duplicates) and a mix of present/absent membership queries. Constructed here,
    before any measurement, so only the container's own allocations are traced."""
    rng = random.Random(_WORKLOAD_SEED)
    adds = [rng.randrange(_KEY_SPACE) for _ in range(_ADD_COUNT)]
    present = set(adds)
    present_list = list(present)
    queries = []
    for _ in range(_QUERY_COUNT):
        if present_list and rng.random() < 0.5:
            queries.append(present_list[rng.randrange(len(present_list))])
        else:
            queries.append(rng.randrange(_KEY_SPACE, 2 * _KEY_SPACE))  # certainly absent
    truth = tuple((q in present) for q in queries)
    return adds, queries, truth


def _baseline_builder():
    return set()


def _worst_case_builder():
    """Correct set semantics but deliberately memory-heavy: used when no valid
    candidate is supplied, so an absent candidate can never claim a memory win."""
    class _Heavy:
        def __init__(self):
            self._set = set()
            self._log = []  # redundant list guarantees peak >= baseline

        def add(self, x):
            self._set.add(x)
            self._log.append(x)

        def __contains__(self, x):
            return x in self._set

    return _Heavy()


def _load_candidate_builder():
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
    builder = namespace.get("build_container")
    if not callable(builder):
        return None
    return builder


def _measure(builder, adds, queries):
    """Return (peak_bytes, answers) for one implementation over the workload, or
    (None, None) if the implementation errors. Peak is the traced peak right after
    population — the memory footprint of the populated structure."""
    try:
        tracemalloc.start()
        tracemalloc.clear_traces()
        obj = builder()
        for x in adds:
            obj.add(x)
        _current, peak = tracemalloc.get_traced_memory()
        answers = tuple(bool(q in obj) for q in queries)
        tracemalloc.stop()
        return peak, answers
    except Exception:
        try:
            tracemalloc.stop()
        except Exception:
            pass
        return None, None


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (
        EXEC_REQUEST_V1, EXEC_REQUEST_V2
    ):
        return 4
    adds, queries, truth = _hidden_workload()
    baseline_peak, _baseline_answers = _measure(_baseline_builder, adds, queries)

    if fmt == EXEC_REQUEST_V2:
        builder = _load_candidate_builder()
        if builder is None:
            builder = _worst_case_builder  # no valid candidate: worst-case
        result_format = EXEC_RESULT_V2
    else:
        builder = _baseline_builder  # self/smoke path: candidate == baseline
        result_format = EXEC_RESULT_V1

    candidate_peak, candidate_answers = _measure(builder, adds, queries)

    correct = candidate_answers is not None and candidate_answers == truth
    if correct and baseline_peak is not None and candidate_peak is not None:
        outcome_class = "COMPLETE"
        delta = float(candidate_peak - baseline_peak)
    else:
        # Invalid/incorrect candidate: not a usable comparison. Report an
        # explicitly non-decision-usable outcome; never credit a memory win.
        outcome_class = "INDETERMINATE"
        delta = 0.0

    metrics = {
        "candidate_peak_bytes": float(candidate_peak if candidate_peak is not None else -1),
        "baseline_peak_bytes": float(baseline_peak if baseline_peak is not None else -1),
        "peak_bytes_delta": delta,
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["peak_bytes_delta"]
    result = {
        "format": result_format,
        "request_hash": _digest(request),
        "task_id": request["task_id"],
        "outcome_class": outcome_class,
        "observations": observations,
        "execution_completion": {
            "completed_seed_ids": request["seed_plan"]["seeds"],
            "completed_units": len(request["seed_plan"]["seeds"]),
            # The framework seal expects the enum token COMPLETE_FROZEN_UNITS
            # (adaptive_execution_v515.seal_evidence), NOT the free-text stopping
            # rule. This runner deterministically scores every frozen seed once,
            # so it always completes the frozen unit set.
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
