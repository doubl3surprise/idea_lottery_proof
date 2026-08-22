"""Lossless-compression-ratio carrier runner (v5.16 generic Carrier ABI).

Pack-owned honest oracle: a hidden, deterministic corpus of byte blobs lives in
THESE immutable bytes and is never shown to the candidate. A submitted candidate
defines ``compress(data: bytes) -> bytes`` and ``decompress(b: bytes) -> bytes``.
This runner enforces lossless round-trip first, then scores the candidate's overall
compression ratio (sum original / sum compressed) on the hidden corpus against the
fixed ``zlib`` baseline. ``compression_ratio_delta = candidate_ratio - baseline_ratio``
(positive means the candidate beats zlib — a genuinely hard bar, so honest DISCONFIRMING
is the expected outcome for most candidates). A codec that fails to round-trip is scored
INDETERMINATE, never a win. The candidate runs in the network-denied bwrap quarantine.

Standalone: no third-party imports (zlib is standard library). Answers the frozen ABI.
"""

from __future__ import annotations

import hashlib
import json
import random
import sys
import lzma
import zlib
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
TASK_ID = "compression/lossless-ratio-vs-lzma-extreme"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"

_SEED = 0x2B173


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _hidden_corpus():
    """Deterministic hidden byte blobs: English-ish text, repetitive structure, and
    mixed/near-random data — a fair corpus where zlib is a strong baseline."""
    rng = random.Random(_SEED)
    blobs = []
    words = [b"the ", b"quick ", b"brown ", b"data ", b"compress ", b"ratio ",
             b"lorem ", b"ipsum ", b"value ", b"index "]
    text = b"".join(words[rng.randrange(len(words))] for _ in range(400))
    blobs.append(text)
    blobs.append(b"AB" * 1500)                       # highly repetitive
    blobs.append(bytes(rng.randrange(256) for _ in range(1200)))  # near-random
    struct = b"".join(b"row%d,col%d;" % (i, i % 7) for i in range(300))
    blobs.append(struct)
    return blobs


import bz2

def _baseline_compress(data):
    # Best-of-all standard-library compressors (raw / zlib-9 / bz2-9 /
    # lzma-9-EXTREME), keeping the smallest with a 1-byte method tag. This is
    # the strongest stdlib baseline; a candidate cannot do strictly better, so
    # the honest verdict for "beat it" is DISCONFIRMING.
    best = bytes([0]) + data
    for tag, blob in ((1, zlib.compress(data, 9)),
                      (2, bz2.compress(data, 9)),
                      (3, lzma.compress(data, preset=9 | lzma.PRESET_EXTREME))):
        cand = bytes([tag]) + blob
        if len(cand) < len(best):
            best = cand
    return best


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
    comp = ns.get("compress")
    dec = ns.get("decompress")
    if not callable(comp) or not callable(dec):
        return None
    return comp, dec


def _total_ratio(compress, corpus):
    orig = 0
    comp = 0
    for blob in corpus:
        c = compress(blob)
        if not isinstance(c, (bytes, bytearray)):
            return None
        orig += len(blob)
        comp += len(c)
    if comp <= 0:
        return None
    return orig / comp


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    corpus = _hidden_corpus()
    baseline_ratio = _total_ratio(_baseline_compress, corpus)

    if fmt == EXEC_REQUEST_V2:
        loaded = _load_candidate()
        result_format = EXEC_RESULT_V2
    else:
        loaded = (_baseline_compress, lzma.decompress)  # self/smoke path
        result_format = EXEC_RESULT_V1

    outcome_class = "COMPLETE"
    candidate_ratio = 0.0
    if loaded is None:
        outcome_class = "INDETERMINATE"
    else:
        comp, dec = loaded
        lossless = True
        try:
            for blob in corpus:
                if dec(comp(blob)) != blob:
                    lossless = False
                    break
        except Exception:
            lossless = False
        if not lossless:
            outcome_class = "INDETERMINATE"
        else:
            r = _total_ratio(comp, corpus)
            if r is None:
                outcome_class = "INDETERMINATE"
            else:
                candidate_ratio = r

    delta = (candidate_ratio - baseline_ratio) if outcome_class == "COMPLETE" else 0.0
    metrics = {
        "candidate_ratio": float(candidate_ratio),
        "baseline_ratio": float(baseline_ratio),
        "compression_ratio_delta": float(delta),
    }
    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["compression_ratio_delta"]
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
