"""Measure host VPK1 packing against the exact pre-optimization source.

Run: python3 benchmarks/v12_packed_memory.py --count 500000 --rounds 9
Use --baseline-source PATH in a source archive without Git history. This
executes the trusted baseline module locally; do not pass untrusted code.
"""
from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import random
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import tracemalloc
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from vanta.data import PackedInts, MAX_COUNT

BASELINE = "e324539e639f1c8a7f251b51684e357a460053da"


def baseline_bytes(args):
    if args.baseline_source:
        return args.baseline_source.read_bytes(), str(args.baseline_source)
    rev = subprocess.check_output(["git", "rev-parse", "--verify", args.baseline_ref], cwd=ROOT, text=True).strip()
    return subprocess.check_output(["git", "show", f"{rev}:vanta/data.py"], cwd=ROOT), rev


def load_baseline(source, root):
    path = root / "baseline_data.py"
    path.write_bytes(source)
    spec = importlib.util.spec_from_file_location("_vanta_v12_baseline", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass type resolution uses sys.modules
    spec.loader.exec_module(module)
    return module.PackedInts


def wide(i):
    return (1 << 50) + i if i & 1 else -(1 << 50) - i


def narrow(i):
    return i % 256 - 128


def oracle(values, fmt, width):
    payload = struct.pack(f"<{len(values)}{fmt}", *values)
    prefix = struct.pack("<4sBBHI", b"VPK1", width, 0, 0, len(values))
    return prefix + struct.pack("<I", zlib.crc32(payload, zlib.crc32(prefix))) + payload


def measure_case(old, new, factory, expected, rounds, memory_rounds):
    implementations = {"baseline": old, "candidate": new}
    times = {key: [] for key in implementations}
    peaks = {key: [] for key in implementations}
    # Warm both paths and verify exact output before measuring.
    for impl in implementations.values():
        assert impl.from_values(factory()).to_wire() == expected

    rng = random.Random(211)
    for _ in range(rounds):
        order = list(implementations)
        rng.shuffle(order)
        for key in order:
            impl = implementations[key]
            start = time.perf_counter_ns()
            wire = impl.from_values(factory()).to_wire()
            elapsed = time.perf_counter_ns() - start
            assert wire == expected  # comparison outside timed interval
            times[key].append(elapsed / 1e6)
            del wire

    # Separate traced measurements avoid timing distortion from tracemalloc.
    # Inputs and oracle were created before tracing; peak includes newly
    # allocated Python buffers and immutable output, not process RSS.
    for _ in range(memory_rounds):
        order = list(implementations)
        rng.shuffle(order)
        for key in order:
            gc.collect()
            tracemalloc.start()
            try:
                wire = implementations[key].from_values(factory()).to_wire()
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            assert wire == expected
            peaks[key].append(peak)
            del wire

    result = {}
    for key in implementations:
        result[key] = {"median_ms": statistics.median(times[key]),
                       "samples_ms": times[key],
                       "median_traced_peak_bytes": statistics.median(peaks[key]),
                       "traced_peak_bytes": peaks[key]}
    result["wire_size_bytes"] = len(expected)
    result["wire_sha256"] = hashlib.sha256(expected).hexdigest()
    result["median_speedup"] = result["baseline"]["median_ms"] / result["candidate"]["median_ms"]
    result["median_peak_reduction_pct"] = 100 * (1 - result["candidate"]["median_traced_peak_bytes"] /
                                                result["baseline"]["median_traced_peak_bytes"])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", default=BASELINE)
    parser.add_argument("--baseline-source", type=Path)
    parser.add_argument("--count", type=int, default=500_000)
    parser.add_argument("--rounds", type=int, default=9)
    parser.add_argument("--memory-rounds", type=int, default=1)
    parser.add_argument("--output", type=Path, default=ROOT / "benchmarks/v12-packed-memory-results.json")
    args = parser.parse_args()
    if not 2 <= args.count <= MAX_COUNT or not 3 <= args.rounds <= 100 or not 1 <= args.memory_rounds <= 5:
        parser.error("invalid count or measurement repetitions")
    source, identity = baseline_bytes(args)
    with tempfile.TemporaryDirectory(prefix="vanta-v12-baseline-") as directory:
        old = load_baseline(source, Path(directory))
        cases = {}
        for label, value_fn, fmt, width in (("wide_iterable", wide, "q", 8),
                                            ("narrow_iterable", narrow, "b", 1),
                                            ("wide_list", wide, "q", 8)):
            values = [value_fn(i) for i in range(args.count)]
            expected = oracle(values, fmt, width)
            if label.endswith("list"):
                factory = lambda: values
            else:
                factory = lambda: (value_fn(i) for i in range(args.count))
            cases[label] = measure_case(old, PackedInts, factory, expected, args.rounds, args.memory_rounds)
            print(label, f"{cases[label]['median_speedup']:.2f}x speed, "
                         f"{cases[label]['median_peak_reduction_pct']:.1f}% traced peak reduction", flush=True)
        result = {"baseline_identity": identity, "baseline_data_py_sha256": hashlib.sha256(source).hexdigest(),
                  "candidate_data_py_sha256": hashlib.sha256((ROOT / "vanta/data.py").read_bytes()).hexdigest(),
                  "platform": platform.platform(), "python": platform.python_version(), "logical_cpus": os.cpu_count(),
                  "count": args.count, "rounds": args.rounds, "memory_rounds": args.memory_rounds, "cases": cases,
                  "notes": "Alternated seeded order; independent struct/zlib oracle; byte equality every run; median timings exclude comparison and tracing. Traced allocation peak includes output, excludes precreated input/oracle; not RSS, not C++/Rust comparison. Shared host noise and native zlib allocations not fully captured."}
        args.output.write_text(json.dumps(result, indent=2) + "\n")


if __name__ == "__main__":
    main()
