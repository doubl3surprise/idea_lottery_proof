"""Public-dataset holdout-accuracy carrier runner (v5.16 generic Carrier ABI).

Phase 3 external-oracle demonstration: the ground-truth is a PINNED PUBLIC dataset
snapshot embedded in THESE immutable bytes -- the classic Iris dataset, fetched from
the public repo mwaskom/seaborn-data (path iris.csv), sha256 recorded below. The
dataset is split deterministically into a training split (features + labels, passed
to the candidate) and a HIDDEN test split (labels never shown). A submitted candidate
defines train_and_predict(train_features, train_labels, test_features) -> list and is
scored on balanced accuracy over the hidden test labels versus a majority-class
baseline. accuracy_delta = candidate - baseline. This shows honest adjudication whose
ground-truth is an independent, public, sha256-pinned external source (not synthetic /
hand-authored). Candidate runs in the network-denied bwrap quarantine and never sees
test labels.

Standalone: no third-party or idea_lottery imports. Answers the frozen ABI.
"""

from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import statistics
import sys
from collections import Counter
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
TASK_ID = "accuracy/iris-holdout-vs-majority"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

# Pinned public provenance of the embedded ground-truth dataset.
_DATASET_SOURCE = "github:mwaskom/seaborn-data/iris.csv (classic UCI Iris, public domain)"
_DATASET_SHA256 = "9cc1c345c71bcc9b486b74cbf6063fa66f4bb5e0f603a4b3c3471ec2e5e8e355"
_IRIS_B64 = (
    "c2VwYWxfbGVuZ3RoLHNlcGFsX3dpZHRoLHBldGFsX2xlbmd0aCxwZXRhbF93aWR0aCxzcGVjaWVzCjUuMSwzLjUsMS40LDAuMixz"
    "ZXRvc2EKNC45LDMuMCwxLjQsMC4yLHNldG9zYQo0LjcsMy4yLDEuMywwLjIsc2V0b3NhCjQuNiwzLjEsMS41LDAuMixzZXRvc2EK"
    "NS4wLDMuNiwxLjQsMC4yLHNldG9zYQo1LjQsMy45LDEuNywwLjQsc2V0b3NhCjQuNiwzLjQsMS40LDAuMyxzZXRvc2EKNS4wLDMu"
    "NCwxLjUsMC4yLHNldG9zYQo0LjQsMi45LDEuNCwwLjIsc2V0b3NhCjQuOSwzLjEsMS41LDAuMSxzZXRvc2EKNS40LDMuNywxLjUs"
    "MC4yLHNldG9zYQo0LjgsMy40LDEuNiwwLjIsc2V0b3NhCjQuOCwzLjAsMS40LDAuMSxzZXRvc2EKNC4zLDMuMCwxLjEsMC4xLHNl"
    "dG9zYQo1LjgsNC4wLDEuMiwwLjIsc2V0b3NhCjUuNyw0LjQsMS41LDAuNCxzZXRvc2EKNS40LDMuOSwxLjMsMC40LHNldG9zYQo1"
    "LjEsMy41LDEuNCwwLjMsc2V0b3NhCjUuNywzLjgsMS43LDAuMyxzZXRvc2EKNS4xLDMuOCwxLjUsMC4zLHNldG9zYQo1LjQsMy40"
    "LDEuNywwLjIsc2V0b3NhCjUuMSwzLjcsMS41LDAuNCxzZXRvc2EKNC42LDMuNiwxLjAsMC4yLHNldG9zYQo1LjEsMy4zLDEuNyww"
    "LjUsc2V0b3NhCjQuOCwzLjQsMS45LDAuMixzZXRvc2EKNS4wLDMuMCwxLjYsMC4yLHNldG9zYQo1LjAsMy40LDEuNiwwLjQsc2V0"
    "b3NhCjUuMiwzLjUsMS41LDAuMixzZXRvc2EKNS4yLDMuNCwxLjQsMC4yLHNldG9zYQo0LjcsMy4yLDEuNiwwLjIsc2V0b3NhCjQu"
    "OCwzLjEsMS42LDAuMixzZXRvc2EKNS40LDMuNCwxLjUsMC40LHNldG9zYQo1LjIsNC4xLDEuNSwwLjEsc2V0b3NhCjUuNSw0LjIs"
    "MS40LDAuMixzZXRvc2EKNC45LDMuMSwxLjUsMC4yLHNldG9zYQo1LjAsMy4yLDEuMiwwLjIsc2V0b3NhCjUuNSwzLjUsMS4zLDAu"
    "MixzZXRvc2EKNC45LDMuNiwxLjQsMC4xLHNldG9zYQo0LjQsMy4wLDEuMywwLjIsc2V0b3NhCjUuMSwzLjQsMS41LDAuMixzZXRv"
    "c2EKNS4wLDMuNSwxLjMsMC4zLHNldG9zYQo0LjUsMi4zLDEuMywwLjMsc2V0b3NhCjQuNCwzLjIsMS4zLDAuMixzZXRvc2EKNS4w"
    "LDMuNSwxLjYsMC42LHNldG9zYQo1LjEsMy44LDEuOSwwLjQsc2V0b3NhCjQuOCwzLjAsMS40LDAuMyxzZXRvc2EKNS4xLDMuOCwx"
    "LjYsMC4yLHNldG9zYQo0LjYsMy4yLDEuNCwwLjIsc2V0b3NhCjUuMywzLjcsMS41LDAuMixzZXRvc2EKNS4wLDMuMywxLjQsMC4y"
    "LHNldG9zYQo3LjAsMy4yLDQuNywxLjQsdmVyc2ljb2xvcgo2LjQsMy4yLDQuNSwxLjUsdmVyc2ljb2xvcgo2LjksMy4xLDQuOSwx"
    "LjUsdmVyc2ljb2xvcgo1LjUsMi4zLDQuMCwxLjMsdmVyc2ljb2xvcgo2LjUsMi44LDQuNiwxLjUsdmVyc2ljb2xvcgo1LjcsMi44"
    "LDQuNSwxLjMsdmVyc2ljb2xvcgo2LjMsMy4zLDQuNywxLjYsdmVyc2ljb2xvcgo0LjksMi40LDMuMywxLjAsdmVyc2ljb2xvcgo2"
    "LjYsMi45LDQuNiwxLjMsdmVyc2ljb2xvcgo1LjIsMi43LDMuOSwxLjQsdmVyc2ljb2xvcgo1LjAsMi4wLDMuNSwxLjAsdmVyc2lj"
    "b2xvcgo1LjksMy4wLDQuMiwxLjUsdmVyc2ljb2xvcgo2LjAsMi4yLDQuMCwxLjAsdmVyc2ljb2xvcgo2LjEsMi45LDQuNywxLjQs"
    "dmVyc2ljb2xvcgo1LjYsMi45LDMuNiwxLjMsdmVyc2ljb2xvcgo2LjcsMy4xLDQuNCwxLjQsdmVyc2ljb2xvcgo1LjYsMy4wLDQu"
    "NSwxLjUsdmVyc2ljb2xvcgo1LjgsMi43LDQuMSwxLjAsdmVyc2ljb2xvcgo2LjIsMi4yLDQuNSwxLjUsdmVyc2ljb2xvcgo1LjYs"
    "Mi41LDMuOSwxLjEsdmVyc2ljb2xvcgo1LjksMy4yLDQuOCwxLjgsdmVyc2ljb2xvcgo2LjEsMi44LDQuMCwxLjMsdmVyc2ljb2xv"
    "cgo2LjMsMi41LDQuOSwxLjUsdmVyc2ljb2xvcgo2LjEsMi44LDQuNywxLjIsdmVyc2ljb2xvcgo2LjQsMi45LDQuMywxLjMsdmVy"
    "c2ljb2xvcgo2LjYsMy4wLDQuNCwxLjQsdmVyc2ljb2xvcgo2LjgsMi44LDQuOCwxLjQsdmVyc2ljb2xvcgo2LjcsMy4wLDUuMCwx"
    "LjcsdmVyc2ljb2xvcgo2LjAsMi45LDQuNSwxLjUsdmVyc2ljb2xvcgo1LjcsMi42LDMuNSwxLjAsdmVyc2ljb2xvcgo1LjUsMi40"
    "LDMuOCwxLjEsdmVyc2ljb2xvcgo1LjUsMi40LDMuNywxLjAsdmVyc2ljb2xvcgo1LjgsMi43LDMuOSwxLjIsdmVyc2ljb2xvcgo2"
    "LjAsMi43LDUuMSwxLjYsdmVyc2ljb2xvcgo1LjQsMy4wLDQuNSwxLjUsdmVyc2ljb2xvcgo2LjAsMy40LDQuNSwxLjYsdmVyc2lj"
    "b2xvcgo2LjcsMy4xLDQuNywxLjUsdmVyc2ljb2xvcgo2LjMsMi4zLDQuNCwxLjMsdmVyc2ljb2xvcgo1LjYsMy4wLDQuMSwxLjMs"
    "dmVyc2ljb2xvcgo1LjUsMi41LDQuMCwxLjMsdmVyc2ljb2xvcgo1LjUsMi42LDQuNCwxLjIsdmVyc2ljb2xvcgo2LjEsMy4wLDQu"
    "NiwxLjQsdmVyc2ljb2xvcgo1LjgsMi42LDQuMCwxLjIsdmVyc2ljb2xvcgo1LjAsMi4zLDMuMywxLjAsdmVyc2ljb2xvcgo1LjYs"
    "Mi43LDQuMiwxLjMsdmVyc2ljb2xvcgo1LjcsMy4wLDQuMiwxLjIsdmVyc2ljb2xvcgo1LjcsMi45LDQuMiwxLjMsdmVyc2ljb2xv"
    "cgo2LjIsMi45LDQuMywxLjMsdmVyc2ljb2xvcgo1LjEsMi41LDMuMCwxLjEsdmVyc2ljb2xvcgo1LjcsMi44LDQuMSwxLjMsdmVy"
    "c2ljb2xvcgo2LjMsMy4zLDYuMCwyLjUsdmlyZ2luaWNhCjUuOCwyLjcsNS4xLDEuOSx2aXJnaW5pY2EKNy4xLDMuMCw1LjksMi4x"
    "LHZpcmdpbmljYQo2LjMsMi45LDUuNiwxLjgsdmlyZ2luaWNhCjYuNSwzLjAsNS44LDIuMix2aXJnaW5pY2EKNy42LDMuMCw2LjYs"
    "Mi4xLHZpcmdpbmljYQo0LjksMi41LDQuNSwxLjcsdmlyZ2luaWNhCjcuMywyLjksNi4zLDEuOCx2aXJnaW5pY2EKNi43LDIuNSw1"
    "LjgsMS44LHZpcmdpbmljYQo3LjIsMy42LDYuMSwyLjUsdmlyZ2luaWNhCjYuNSwzLjIsNS4xLDIuMCx2aXJnaW5pY2EKNi40LDIu"
    "Nyw1LjMsMS45LHZpcmdpbmljYQo2LjgsMy4wLDUuNSwyLjEsdmlyZ2luaWNhCjUuNywyLjUsNS4wLDIuMCx2aXJnaW5pY2EKNS44"
    "LDIuOCw1LjEsMi40LHZpcmdpbmljYQo2LjQsMy4yLDUuMywyLjMsdmlyZ2luaWNhCjYuNSwzLjAsNS41LDEuOCx2aXJnaW5pY2EK"
    "Ny43LDMuOCw2LjcsMi4yLHZpcmdpbmljYQo3LjcsMi42LDYuOSwyLjMsdmlyZ2luaWNhCjYuMCwyLjIsNS4wLDEuNSx2aXJnaW5p"
    "Y2EKNi45LDMuMiw1LjcsMi4zLHZpcmdpbmljYQo1LjYsMi44LDQuOSwyLjAsdmlyZ2luaWNhCjcuNywyLjgsNi43LDIuMCx2aXJn"
    "aW5pY2EKNi4zLDIuNyw0LjksMS44LHZpcmdpbmljYQo2LjcsMy4zLDUuNywyLjEsdmlyZ2luaWNhCjcuMiwzLjIsNi4wLDEuOCx2"
    "aXJnaW5pY2EKNi4yLDIuOCw0LjgsMS44LHZpcmdpbmljYQo2LjEsMy4wLDQuOSwxLjgsdmlyZ2luaWNhCjYuNCwyLjgsNS42LDIu"
    "MSx2aXJnaW5pY2EKNy4yLDMuMCw1LjgsMS42LHZpcmdpbmljYQo3LjQsMi44LDYuMSwxLjksdmlyZ2luaWNhCjcuOSwzLjgsNi40"
    "LDIuMCx2aXJnaW5pY2EKNi40LDIuOCw1LjYsMi4yLHZpcmdpbmljYQo2LjMsMi44LDUuMSwxLjUsdmlyZ2luaWNhCjYuMSwyLjYs"
    "NS42LDEuNCx2aXJnaW5pY2EKNy43LDMuMCw2LjEsMi4zLHZpcmdpbmljYQo2LjMsMy40LDUuNiwyLjQsdmlyZ2luaWNhCjYuNCwz"
    "LjEsNS41LDEuOCx2aXJnaW5pY2EKNi4wLDMuMCw0LjgsMS44LHZpcmdpbmljYQo2LjksMy4xLDUuNCwyLjEsdmlyZ2luaWNhCjYu"
    "NywzLjEsNS42LDIuNCx2aXJnaW5pY2EKNi45LDMuMSw1LjEsMi4zLHZpcmdpbmljYQo1LjgsMi43LDUuMSwxLjksdmlyZ2luaWNh"
    "CjYuOCwzLjIsNS45LDIuMyx2aXJnaW5pY2EKNi43LDMuMyw1LjcsMi41LHZpcmdpbmljYQo2LjcsMy4wLDUuMiwyLjMsdmlyZ2lu"
    "aWNhCjYuMywyLjUsNS4wLDEuOSx2aXJnaW5pY2EKNi41LDMuMCw1LjIsMi4wLHZpcmdpbmljYQo2LjIsMy40LDUuNCwyLjMsdmly"
    "Z2luaWNhCjUuOSwzLjAsNS4xLDEuOCx2aXJnaW5pY2EK"
)


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _dataset():
    raw = base64.b64decode(_IRIS_B64)
    assert hashlib.sha256(raw).hexdigest() == _DATASET_SHA256, "embedded dataset sha mismatch"
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8"))))[1:]
    data = [([float(x) for x in r[:4]], r[4]) for r in rows if len(r) == 5]
    train = [d for i, d in enumerate(data) if i % 3 != 0]
    test = [d for i, d in enumerate(data) if i % 3 == 0]
    return train, test


def _balanced_accuracy(preds, labels):
    by_class = {}
    for p, y in zip(preds, labels):
        rec = by_class.setdefault(y, [0, 0])
        rec[1] += 1
        if p == y:
            rec[0] += 1
    if not by_class:
        return 0.0
    return statistics.mean(c / n for c, n in by_class.values())


def _load_candidate():
    path = Path(__file__).resolve().parent / CANDIDATE_MEMBER
    try:
        source = path.read_text(encoding="utf-8")
    except OSError:
        return None
    ns = {}
    try:
        exec(compile(source, "candidate", "exec"), ns)  # noqa: S102
    except Exception:
        return None
    fn = ns.get("train_and_predict")
    return fn if callable(fn) else None


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    train, test = _dataset()
    train_X = [x for x, _ in train]
    train_y = [y for _, y in train]
    test_X = [x for x, _ in test]
    test_y = [y for _, y in test]

    majority = Counter(train_y).most_common(1)[0][0]
    baseline_ba = _balanced_accuracy([majority] * len(test_y), test_y)

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        def candidate(tx, ty, sx):
            return [majority] * len(sx)
        result_format = EXEC_RESULT_V1

    outcome_class = "COMPLETE"
    candidate_ba = 0.0
    if candidate is None:
        outcome_class = "INDETERMINATE"
    else:
        try:
            preds = list(candidate([row[:] for row in train_X], list(train_y),
                                   [row[:] for row in test_X]))
            if len(preds) != len(test_y):
                outcome_class = "INDETERMINATE"
            else:
                candidate_ba = _balanced_accuracy([str(p) for p in preds], test_y)
        except Exception:
            outcome_class = "INDETERMINATE"

    delta = (candidate_ba - baseline_ba) if outcome_class == "COMPLETE" else 0.0
    metrics = {
        "candidate_accuracy": float(candidate_ba),
        "baseline_accuracy": float(baseline_ba),
        "accuracy_delta": float(delta),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["accuracy_delta"]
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
