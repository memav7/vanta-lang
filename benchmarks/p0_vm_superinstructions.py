"""Interleaved prepared VM benchmark with ordinary-new allocation counts.

Build the C++ harness against baseline and candidate execute/verify sources
using identical compiler flags; provide both executables to this runner.
"""
import argparse
import json
import platform
import random
import statistics
import subprocess
from pathlib import Path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", required=True, type=Path)
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--baseline-ref", required=True)
    p.add_argument("--compiler", required=True,
                   help="Compiler and flags shared by both builds")
    p.add_argument("--rounds", type=int, default=9)
    p.add_argument("--output", type=Path, default=Path("benchmarks/p0-vm-superinstructions-results.json"))
    args = p.parse_args()
    if not 3 <= args.rounds <= 99:
        p.error("rounds must be 3..99")
    executables = {"baseline": args.baseline.resolve(), "candidate": args.candidate.resolve()}
    rng = random.Random(20261224)
    report = {"baseline_ref": args.baseline_ref, "compiler": args.compiler,
              "platform": platform.platform(), "rounds": args.rounds,
              "candidate_variant": "verified warm local-register integer superinstructions",
              "workload": "100000 iterations per trial; prepared VM invocation only. "
                          "CPU time is process CPU consumption for the single-thread guest workload. "
                          "Ordinary C++ operator new calls and requested bytes measured in a separate pass; "
                          "not peak memory, process RSS or total allocator traffic.",
              "cases": {}}

    def run(engine, case):
        result = subprocess.run([str(executables[engine]), case], capture_output=True,
                                text=True, check=True, timeout=60)
        sample = json.loads(result.stdout)
        if sample["checksum"] != (700000 if case == "wide" else 100000):
            raise ValueError("checksum mismatch")
        return sample

    for case in ("call", "wide", "scalar", "scalar-controlled"):
        results = {k: [] for k in executables}
        for engine in executables:
            run(engine, case)
        for _ in range(args.rounds):
            order = list(executables)
            rng.shuffle(order)
            for engine in order:
                results[engine].append(run(engine, case))
        summary = {}
        for engine, samples in results.items():
            ms = [s["ns"] / 1e6 for s in samples]
            cpu = [s["cpu_ns"] / 1e6 for s in samples]
            summary[engine] = {"median_ms": statistics.median(ms), "samples_ms": ms,
                               "median_cpu_ms": statistics.median(cpu), "samples_cpu_ms": cpu,
                               "new_calls": sorted({s["new_calls"] for s in samples}),
                               "new_bytes": sorted({s["new_bytes"] for s in samples})}
        summary["speedup"] = summary["baseline"]["median_ms"] / summary["candidate"]["median_ms"]
        summary["cpu_speedup"] = summary["baseline"]["median_cpu_ms"] / summary["candidate"]["median_cpu_ms"]
        report["cases"][case] = summary
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
