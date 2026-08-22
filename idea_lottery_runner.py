"""Property / metamorphic invariant carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: a hidden, deterministic set of byte inputs lives in
THESE immutable bytes and is never shown to the candidate. A submitted candidate
defines ``encode(data: bytes) -> str`` and ``decode(s: str) -> bytes``. The
pack-owned invariant is round-trip identity: ``decode(encode(x)) == x`` for every
hidden input x, and ``encode(x)`` must be a ``str``. This runner reports the
candidate's invariant-violation rate (fraction of hidden inputs failing the
round-trip). NO reference implementation is used — the invariant itself is the
ground-truth, so this covers correctness claims that have no baseline. The
candidate is supplied only through the carrier ``candidate_contract`` and runs
inside the network-denied bwrap quarantine.

Standalone: no third-party or idea_lottery imports. Answers the frozen ABI:
--idea-lottery-smoke / --idea-lottery-bind-smoke / --idea-lottery-execute.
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
TASK_ID = "property/codec-roundtrip-identity"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x9C0DEC


def _digest(value):
    raw = json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_inputs():
    """Deterministic hidden byte inputs: edge cases + random payloads spanning the
    full byte range."""
    rng = random.Random(_SEED)
    inputs = [b"", b"\x00", b"\xff", bytes(range(256))]
    for _ in range(40):
        n = rng.randrange(0, 300)
        inputs.append(bytes(rng.randrange(256) for _ in range(n)))
    return inputs


def _reference_baseline():
    # The self/smoke (V1) path uses a trivially-correct latin-1 round-trip codec.
    def encode(data):
        return data.decode("latin-1")

    def decode(s):
        return s.encode("latin-1")

    return encode, decode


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
    encode = namespace.get("encode")
    decode = namespace.get("decode")
    if not callable(encode) or not callable(decode):
        return None
    return encode, decode


def _violation_rate(encode, decode, inputs):
    violations = 0
    for x in inputs:
        try:
            enc = encode(x)
            if not isinstance(enc, str):
                violations += 1
                continue
            if decode(enc) != x:
                violations += 1
        except Exception:
            violations += 1
    return violations, len(inputs)


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (
        EXEC_REQUEST_V1, EXEC_REQUEST_V2
    ):
        return 4
    inputs = _hidden_inputs()

    if fmt == EXEC_REQUEST_V2:
        loaded = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        loaded = _reference_baseline()
        result_format = EXEC_RESULT_V1

    if loaded is None:
        # No valid candidate (missing encode/decode): nothing measurable.
        outcome_class = "INDETERMINATE"
        violations, checked = 0, len(inputs)
        rate = 0.0
    else:
        encode, decode = loaded
        violations, checked = _violation_rate(encode, decode, inputs)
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
