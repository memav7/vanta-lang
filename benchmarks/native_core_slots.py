"""Matched compiler-only slot allocation benchmark, one fixed native library.

Use an already-built baseline library for both artifacts. The baseline lowering
module is loaded from a caller-selected trusted local Git commit.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path
from statistics import median
from time import perf_counter_ns
import types

from vanta.bytecode import compile_source
from vanta.embed import Program, Limits, EmbedError


def load_baseline(ref):
    raw = subprocess.check_output(["git", "show", f"{ref}:vanta/bytecode.py"])
    mod = types.ModuleType("vanta._slots_baseline")
    sys.modules[mod.__name__] = mod
    exec(compile(raw, f"git:{ref}/vanta/bytecode.py", "exec"), mod.__dict__)
    return mod.compile_source, hashlib.sha256(raw).hexdigest()


def budget_floor(p, expected):
    lo, hi = 1, 64 * 1024 * 1024
    assert p.invoke("hot", limits=Limits(allocation_bytes=hi)).value == expected
    while lo < hi:
        mid = (lo + hi) // 2
        try:
            assert p.invoke("hot", limits=Limits(allocation_bytes=mid)).value == expected
        except EmbedError:
            lo = mid + 1
        else:
            hi = mid
    return lo


def benchmark(artifacts, lib, rounds, calls, expected):
    results = {}
    for label, artifact in artifacts.items():
        frame = next(int(line.split()[3]) for line in artifact.decode().splitlines()
                     if line.startswith("FUNC hot "))
        with Program(artifact, library=lib) as p:
            floor = budget_floor(p, expected)
        results[label] = {"artifact_bytes": len(artifact), "frame_slots": frame,
                          "minimum_logical_budget_bytes": floor, "prepare_samples_ms": [],
                          "invoke_samples_us": []}
    for r in range(rounds):
        order = list(artifacts)
        if r % 2:
            order.reverse()
        for name in order:
            start = perf_counter_ns()
            with Program(artifacts[name], library=lib) as p:
                results[name]["prepare_samples_ms"].append((perf_counter_ns()-start)/1e6)
                assert p.invoke("hot").value == expected
                start = perf_counter_ns()
                checksum = sum(p.invoke("hot").value for _ in range(calls))
                results[name]["invoke_samples_us"].append((perf_counter_ns()-start)/1000/calls)
                assert checksum == calls * expected
    for item in results.values():
        item["prepare_median_ms"] = median(item["prepare_samples_ms"])
        item["invoke_median_us"] = median(item["invoke_samples_us"])
    return results


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--baseline-ref", required=True)
    args.add_argument("--library", type=Path, required=True)
    args.add_argument("--branches", type=int, default=240)
    args.add_argument("--rounds", type=int, default=9)
    args.add_argument("--calls", type=int, default=100)
    a = args.parse_args()
    source = "fn main() {} fn hot() -> Int { var total=0;" + "".join(
        f"if true {{ let n={i}; total=total+n; }}" for i in range(a.branches)
    ) + "return total; }"
    before, sha = load_baseline(a.baseline_ref)
    artifacts = {"baseline": before(source).encode(), "candidate": compile_source(source).encode()}
    result = benchmark(artifacts, a.library.resolve(), a.rounds, a.calls, sum(range(a.branches)))
    print(json.dumps({"baseline_ref": a.baseline_ref,
                      "baseline_compiler_sha256": sha,
                      "candidate_compiler_sha256": hashlib.sha256(Path("vanta/bytecode.py").read_bytes()).hexdigest(),
                      "library_sha256": hashlib.sha256(a.library.read_bytes()).hexdigest(), "platform": platform.platform(),
                      "python": platform.python_version(), "branches": a.branches,
                      "rounds": a.rounds, "calls_per_round": a.calls,
                      "results": result}, indent=2))


if __name__ == "__main__":
    main()
