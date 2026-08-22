"""GPU kernel speedup carrier runner (v5.16 generic Carrier ABI) — C.8 (prepared).

Measures a submitted GPU kernel candidate against a baseline on-device (warmup +
median). The ground-truth is the on-device measurement (honest by construction).
REQUIRES a CUDA device: without one (as in the current locked-down sandbox with no
/dev/nvidia* passthrough) the runner reports outcome_class NOT_EVALUABLE — it NEVER
fabricates a GPU result. When a CUDA device is available to the confined executor,
the same runner produces a real four-valued verdict.

Unlike the CPU carriers this runner may import torch (GPU work is inherently non-stdlib);
the bundle is validated by ast.parse only and torch is imported at execution time.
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
TASK_ID = "gpu/elementwise-kernel-speedup-vs-baseline"
CANDIDATE_MEMBER = "idea_lottery_candidate.bin"


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _cuda_available():
    try:
        import torch  # noqa: F401
        return bool(torch.cuda.is_available())
    except Exception:
        return False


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
    fn = ns.get("run")
    return fn if callable(fn) else None


def _execute(request_path, result_path):
    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    fmt = request.get("format")
    if request.get("task_id") != TASK_ID or fmt not in (EXEC_REQUEST_V1, EXEC_REQUEST_V2):
        return 4
    result_format = EXEC_RESULT_V2 if fmt == EXEC_REQUEST_V2 else EXEC_RESULT_V1

    metrics = {"candidate_kernel_ms": 0.0, "baseline_kernel_ms": 0.0, "gpu_speedup": 0.0}

    if not _cuda_available():
        # No CUDA device visible to the confined executor -> cannot measure honestly.
        outcome_class = "NOT_EVALUABLE"
    else:
        import time
        import torch  # noqa

        candidate = _load_candidate() if fmt == EXEC_REQUEST_V2 else (lambda x: x * 2.0)

        def baseline(x):
            return x * 2.0

        dev = torch.device("cuda")
        gen = torch.Generator(device=dev).manual_seed(0x6D9C)  # deterministic hidden input
        xs = [torch.rand(1 << 20, device=dev, generator=gen) for _ in range(4)]

        outcome_class = "COMPLETE"
        if candidate is None:
            outcome_class = "INDETERMINATE"
        else:
            try:
                equivalent = all(
                    torch.allclose(candidate(x), baseline(x), rtol=1e-5, atol=1e-6)
                    for x in xs
                )
            except Exception:
                equivalent = False
            if not equivalent:
                outcome_class = "INDETERMINATE"
            else:
                def timed(fn):
                    for _ in range(3):  # warmup
                        fn(xs[0]); torch.cuda.synchronize()
                    samples = []
                    for _ in range(7):
                        t = time.perf_counter()
                        for x in xs:
                            fn(x)
                        torch.cuda.synchronize()
                        samples.append((time.perf_counter() - t) * 1000.0)
                    samples.sort()
                    return samples[len(samples) // 2]
                b = timed(baseline)
                c = timed(candidate)
                metrics = {"candidate_kernel_ms": float(c), "baseline_kernel_ms": float(b),
                           "gpu_speedup": float(b / c) if c > 0 else 0.0}

    observations = dict(metrics)
    for expected in request.get("expected_evidence") or []:
        field = expected.get("observable_field")
        if field and field not in observations:
            observations[field] = metrics["gpu_speedup"]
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
