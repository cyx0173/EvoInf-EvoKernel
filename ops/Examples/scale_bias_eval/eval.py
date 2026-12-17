"""Example custom evaluation script for hiker custom ops.

Contract (same command line and output as the stock `sol-execbench` CLI, so hiker can call
either one):

    python3 eval.py <problem_dir> --solution <solution.json> --config <config.json>
                    --timeout <seconds> -o <traces.jsonl>

- <problem_dir> holds definition.json (with the reference source inlined under
  "reference") and workload.jsonl (possibly a subset; keep each line's uuid).
- <config.json>: warmup_runs, iterations, seed, benchmark_reference.
- Write one JSON line per workload to <traces.jsonl>:
    {"workload": {"uuid": ..., "axes": {...}},
     "evaluation": {"status": "PASSED" | "INCORRECT_NUMERICAL" | "RUNTIME_ERROR" | ...,
                    "performance": {"latency_ms": float, "reference_latency_ms": float?},
                    "environment": {"hardware": str}}}
  A workload is scored only if status == "PASSED" and latency_ms > 0.

This example is deliberately simple: plain torch, CUDA-event timing, allclose correctness,
return-value style solutions only (no destination passing). It has none of sol-execbench's
reward-hack defenses -- use it as a template for operators the stock evaluator cannot
handle, not as a replacement for it.
"""

import argparse
import importlib.util
import json
import pathlib
import statistics
import sys
import types

import torch


def load_module(name: str, path: pathlib.Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def as_list(out):
    return list(out) if isinstance(out, (tuple, list)) else [out]


def time_ms(fn, args, warmup: int, iters: int) -> float:
    for _ in range(warmup):
        fn(*args)
    torch.cuda.synchronize()
    times = []
    for _ in range(iters):
        start, end = torch.cuda.Event(enable_timing=True), torch.cuda.Event(enable_timing=True)
        start.record()
        fn(*args)
        end.record()
        torch.cuda.synchronize()
        times.append(start.elapsed_time(end))
    return statistics.median(times)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("problem_dir")
    p.add_argument("--solution", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--timeout", type=int, default=600)
    p.add_argument("-o", "--output", required=True)
    a = p.parse_args()

    problem = pathlib.Path(a.problem_dir)
    definition = json.loads((problem / "definition.json").read_text())
    workloads = [json.loads(ln) for ln in (problem / "workload.jsonl").read_text().splitlines()
                 if ln.strip()]
    cfg = json.loads(pathlib.Path(a.config).read_text())
    sol_path = pathlib.Path(a.solution)
    solution = json.loads(sol_path.read_text())
    file, _, symbol = solution["spec"]["entry_point"].partition("::")

    ref_file = pathlib.Path(a.output).parent / "_reference.py"
    ref_file.write_text(definition["reference"])
    ref = load_module("_hiker_reference", ref_file)
    user = load_module("_hiker_solution", sol_path.parent / file)
    user_fn, ref_fn = getattr(user, symbol), ref.run
    get_inputs = getattr(ref, definition.get("custom_inputs_entrypoint") or "get_inputs")
    names = list(definition["inputs"])
    device = torch.device("cuda:0")

    with open(a.output, "w") as out:
        for w in workloads:
            ev = {"status": "PASSED", "performance": {},
                  "environment": {"hardware": torch.cuda.get_device_name(0)}}
            try:
                torch.manual_seed(int(cfg.get("seed", 0)))
                inputs = get_inputs(w["axes"], device)
                args = [inputs[n] for n in names]
                want = as_list(ref_fn(*args))
                got = as_list(user_fn(*args))
                tol = w.get("tolerance") or {}
                atol, rtol = tol.get("max_atol", 1e-2), tol.get("max_rtol", 1e-2)
                if len(got) != len(want) or not all(
                        g.shape == r.shape and g.dtype == r.dtype
                        and torch.allclose(g.float(), r.float(), atol=atol, rtol=rtol)
                        for g, r in zip(got, want)):
                    ev["status"] = "INCORRECT_NUMERICAL"
                else:
                    warmup, iters = int(cfg.get("warmup_runs", 10)), int(cfg.get("iterations", 50))
                    ev["performance"]["latency_ms"] = time_ms(user_fn, args, warmup, iters)
                    if cfg.get("benchmark_reference"):
                        ev["performance"]["reference_latency_ms"] = time_ms(
                            ref_fn, args, warmup, iters)
            except Exception as e:  # report, keep going with the next workload
                ev["status"] = "RUNTIME_ERROR"
                ev["log"] = repr(e)
            out.write(json.dumps({"definition": definition["name"],
                                  "workload": {"uuid": w["uuid"], "axes": w["axes"]},
                                  "evaluation": ev}) + "\n")
            out.flush()
            print(f"{w['uuid']}: {ev['status']} {ev['performance']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
