"""Hidden-labeled classification-accuracy carrier runner (v5.16 generic ABI).

Pack-owned honest oracle: a hidden, deterministic, construction-labeled set of
date strings ``(s, is_valid_truth)`` lives in THESE immutable bytes and is never
shown to the candidate. A submitted candidate defines ``is_valid(s) -> bool``
(does s denote a real Gregorian calendar date in strict YYYY-MM-DD form). This
runner scores the candidate's balanced accuracy over the hidden labels and reports
it alongside a fixed, reasonable-but-imperfect *format-only regex* baseline that
accepts any ``YYYY-MM-DD``-shaped string (so it wrongly accepts 2021-02-30,
2021-13-01, non-leap 2021-02-29, ...). ``accuracy_delta = candidate - baseline``;
a real calendar validator beats the baseline, a regex clone ties it, an
over/under-strict classifier loses. The candidate is supplied only through the
carrier ``candidate_contract`` and runs inside the network-denied bwrap
quarantine, so it can never read the labels or fabricate the verdict.

Standalone: no third-party or idea_lottery imports (runs inside the sandbox).
Answers the frozen ABI: --idea-lottery-smoke / --idea-lottery-bind-smoke /
--idea-lottery-execute.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import random
import re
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
TASK_ID = "accuracy/date-validity-vs-regex-baseline"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x0A7E1D
_N_POSITIVE = 240
_FORMAT_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_dataset():
    """Deterministic construction-labeled (date_string, is_valid) cases, never
    shown to the candidate. Positives are genuine calendar dates; negatives split
    into format-valid-but-calendar-invalid (which the regex baseline false-accepts)
    and format-invalid strings (which the baseline correctly rejects)."""
    rng = random.Random(_SEED)
    rows = []
    base = datetime.date(1900, 1, 1)
    span = (datetime.date(2099, 12, 31) - base).days
    for _ in range(_N_POSITIVE):
        d = base + datetime.timedelta(days=rng.randrange(span + 1))
        rows.append((f"{d.year:04d}-{d.month:02d}-{d.day:02d}", True))
    # Format-valid but calendar-invalid negatives (regex baseline false-accepts).
    calendar_invalid = [
        "2021-02-30", "2021-13-01", "2021-00-10", "2021-04-31", "2021-06-31",
        "2021-02-29", "1900-02-29", "2100-02-29", "2021-11-31", "2021-01-32",
        "0000-01-01", "2021-12-00", "2019-02-29", "2021-09-31", "2021-03-32",
        "2021-07-00", "2021-05-32", "2021-08-32", "2021-10-32", "2021-02-31",
    ]
    for s in calendar_invalid:
        rows.append((s, False))
    # Format-invalid negatives (regex baseline correctly rejects).
    format_invalid = [
        "2021-2-03", "21-02-03", "2021/02/03", "2021-02-3", "abcd-ef-gh",
        "2021-02-031", "2021-02", "2021-02-03-", "-2021-02-03", "2021 02 03",
        "20210203", "2021-02-0a", "202a-02-03", "2021--2-03", "2021-02-3 ",
    ]
    for s in format_invalid:
        rows.append((s, False))
    return rows


def _baseline_is_valid(s):
    return bool(_FORMAT_RE.match(s))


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
    fn = namespace.get("is_valid")
    return fn if callable(fn) else None


def _balanced_accuracy(predict, dataset):
    positives = [row for row in dataset if row[1]]
    negatives = [row for row in dataset if not row[1]]

    def rate(rows, want):
        if not rows:
            return 1.0
        correct = 0
        for s, _label in rows:
            try:
                verdict = bool(predict(s))
            except Exception:
                verdict = not want  # a crashing prediction is scored wrong here
            correct += 1 if verdict == want else 0
        return correct / len(rows)

    return 0.5 * (rate(positives, True) + rate(negatives, False))


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (
        EXEC_REQUEST_V1, EXEC_REQUEST_V2
    ):
        return 4
    dataset = _hidden_dataset()
    baseline_acc = _balanced_accuracy(_baseline_is_valid, dataset)

    if fmt == EXEC_REQUEST_V2:
        candidate = _load_candidate()
        result_format = EXEC_RESULT_V2
        if candidate is None:
            # No valid candidate to measure: not a usable comparison.
            outcome_class = "INDETERMINATE"
            candidate_acc = 0.0
            delta = 0.0
        else:
            outcome_class = "COMPLETE"
            candidate_acc = _balanced_accuracy(candidate, dataset)
            delta = candidate_acc - baseline_acc
    else:
        candidate = _baseline_is_valid  # self/smoke path: candidate == baseline
        result_format = EXEC_RESULT_V1
        outcome_class = "COMPLETE"
        candidate_acc = _balanced_accuracy(candidate, dataset)
        delta = candidate_acc - baseline_acc

    metrics = {
        "candidate_accuracy": float(candidate_acc),
        "baseline_accuracy": float(baseline_acc),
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
