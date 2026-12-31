"""Hiker custom evaluator for BF16 RMSNorm on Ascend NPU."""

import argparse
import importlib.util
import json
import statistics
import sys
import time
from pathlib import Path

import torch
import torch_npu  # noqa: F401


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def time_ms(fn, args, config):
    for _ in range(config.get("warmup_runs", 10)):
        fn(*args)
    torch.npu.synchronize()
    samples = []
    for _ in range(config.get("iterations", 50)):
        start = time.perf_counter()
        fn(*args)
        torch.npu.synchronize()
        samples.append((time.perf_counter() - start) * 1000)
    return statistics.median(samples)


def matches(actual, expected, tolerance):
    if isinstance(actual, (tuple, list)) and len(actual) == 1:
        actual = actual[0]
    return (
        isinstance(actual, torch.Tensor)
        and actual.shape == expected.shape
        and actual.dtype == expected.dtype
        and actual.device == expected.device
        and torch.allclose(
            actual.float(), expected.float(),
            atol=tolerance["max_atol"], rtol=tolerance["max_rtol"],
        )
    )


@torch.no_grad()
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("problem_dir", type=Path)
    parser.add_argument("--solution", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("-o", "--output", type=Path, required=True)
    opts = parser.parse_args()

    definition = json.loads((opts.problem_dir / "definition.json").read_text())
    config = json.loads(opts.config.read_text())
    solution = json.loads(opts.solution.read_text())
    filename, symbol = solution["spec"]["entry_point"].split("::")
    # A quick evaluation can stage just the selected workload lines in problem_dir.
    reference = load_module("_reference", Path(__file__).with_name("reference.py"))
    candidate = load_module("_solution", opts.solution.parent / filename)
    run = getattr(candidate, symbol)
    device = torch.device("npu:0")
    hardware = torch.npu.get_device_name(0)
    workloads = (opts.problem_dir / "workload.jsonl").read_text().splitlines()
    with opts.output.open("w") as out:
        for workload in map(json.loads, filter(str.strip, workloads)):
            result = {"environment": {"hardware": hardware}, "performance": {}}
            try:
                torch.manual_seed(config.get("seed", 0))
                inputs = reference.get_inputs(workload["axes"], device)
                args = [inputs[name] for name in definition["inputs"]]
                expected = reference.run(*args)
                if matches(run(*args), expected, workload["tolerance"]):
                    perf = {"latency_ms": time_ms(run, args, config)}
                    if config.get("benchmark_reference"):
                        perf["reference_latency_ms"] = time_ms(reference.run, args, config)
                    result.update(status="PASSED", performance=perf)
                else:
                    result["status"] = "INCORRECT_NUMERICAL"
            except Exception as exc:
                result.update(status="RUNTIME_ERROR", log=repr(exc))
            trace = {
                "definition": definition["name"],
                "workload": {"uuid": workload["uuid"], "axes": workload["axes"]},
                "evaluation": result,
            }
            print(json.dumps(trace), file=out, flush=True)
            print(workload["uuid"], result, flush=True)


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    main()
