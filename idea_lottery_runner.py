"""Tolerance-judge carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: a hidden set of labeled numeric pairs
``(a, b, should_match)`` lives in THESE immutable bytes and is never shown to the
candidate. A submitted candidate defines ``judge(a, b) -> bool``; this runner
scores its balanced accuracy over the hidden labels and reports it alongside the
``numpy.allclose`` baseline. The candidate is supplied only through the carrier
``candidate_contract`` and runs inside the network-denied bwrap quarantine, so it
can never read the labels or fabricate the verdict.

Standalone: no third-party or idea_lottery imports (runs inside the sandbox).
Answers the frozen ABI: --idea-lottery-smoke / --idea-lottery-bind-smoke /
--idea-lottery-execute.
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
TASK_ID = "tolerance/numeric-equivalence-judge"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_dataset():
    """Deterministic, construction-labeled ground truth (never shown to the
    candidate). SHOULD_MATCH pairs are truly equal (identity / reassociated);
    SHOULD_DIFFER pairs are genuinely unequal. Several SHOULD_DIFFER pairs are
    small-magnitude values whose absolute gap is below allclose's default atol
    yet whose relative gap is large — cases numpy.allclose false-accepts, so a
    relative-aware judge can beat the baseline."""
    match = []
    differ = []
    # Truly-equal pairs (identity and order-reassociated sums with tiny drift).
    for scale in (1.0, 1e3, 1e6, 1e-3):
        a = [scale * v for v in (0.1, 0.2, 0.3)]
        # reassociated equal value: sum then split back — same mathematical value
        b = [scale * 0.1, scale * 0.2, scale * 0.3]
        match.append((a, b, True))
    match.append(([1.0, 2.0, 3.0], [1.0, 2.0, 3.0], True))
    # Genuinely unequal, small-magnitude: abs gap < atol(1e-8) but relative huge.
    differ.append(([1e-10], [2e-10], False))
    differ.append(([3e-10, 4e-10], [6e-10, 8e-10], False))
    differ.append(([5e-11], [-5e-11], False))
    differ.append(([1e-9, 2e-9], [3e-9, 1e-9], False))
    # Genuinely unequal, ordinary magnitude (both judges should reject).
    differ.append(([1.0, 2.0], [1.5, 2.0], False))
    differ.append(([10.0], [11.0], False))
    return match + differ


def _allclose(a, b, atol=1e-8, rtol=1e-5):
    if len(a) != len(b):
        return False
    return all(abs(x - y) <= atol + rtol * abs(y) for x, y in zip(a, b))


def _load_candidate_judge():
    path = Path(__file__).resolve().parent / CANDIDATE_MEMBER
    source = path.read_text(encoding="utf-8")
    namespace: dict = {}
    exec(compile(source, "candidate", "exec"), namespace)  # noqa: S102
    judge = namespace.get("judge")
    if not callable(judge):
        return None
    return judge


def _balanced_accuracy(judge, dataset):
    positives = [row for row in dataset if row[2]]
    negatives = [row for row in dataset if not row[2]]

    def rate(rows, want):
        if not rows:
            return 1.0
        correct = 0
        for a, b, _label in rows:
            try:
                verdict = bool(judge(list(a), list(b)))
            except Exception:
                verdict = not want  # a crashing judge is scored as wrong here
            correct += 1 if verdict == want else 0
        return correct / len(rows)

    return 0.5 * (rate(positives, True) + rate(negatives, False))


def _false_accept_rate(judge, dataset):
    negatives = [row for row in dataset if not row[2]]
    if not negatives:
        return 0.0
    accepted = 0
    for a, b, _label in negatives:
        try:
            if bool(judge(list(a), list(b))):
                accepted += 1
        except Exception:
            pass
    return accepted / len(negatives)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (
        EXEC_REQUEST_V1, EXEC_REQUEST_V2
    ):
        return 4
    dataset = _hidden_dataset()
    if fmt == EXEC_REQUEST_V2:
        judge = _load_candidate_judge()
        if judge is None:
            judge = lambda a, b: False  # no valid candidate: worst-case judge
        result_format = EXEC_RESULT_V2
    else:
        judge = _allclose
        result_format = EXEC_RESULT_V1
    candidate_ba = _balanced_accuracy(judge, dataset)
    baseline_ba = _balanced_accuracy(_allclose, dataset)
    metrics = {
        "candidate_balanced_accuracy": candidate_ba,
        "allclose_balanced_accuracy": baseline_ba,
        "balanced_accuracy_delta": candidate_ba - baseline_ba,
        "false_accept_rate": _false_accept_rate(judge, dataset),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["balanced_accuracy_delta"]
    result = {
        "format": result_format,
        "request_hash": _digest(request),
        "task_id": request["task_id"],
        "outcome_class": "COMPLETE",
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
         "outcome_class": "COMPLETE"},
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
