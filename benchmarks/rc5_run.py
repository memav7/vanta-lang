"""Validated VPK1 RC2 comparison and process-level latency / RSS benchmark."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MEASURE = None


def summary(samples):
    """Nearest-rank empirical percentiles; all raw samples retained."""
    values = sorted(samples)
    if not values:
        raise ValueError("no samples")
    return {"median": statistics.median(values),
            "p95": values[math.ceil(.95 * len(values)) - 1],
            "p99": values[math.ceil(.99 * len(values)) - 1],
            "min": values[0], "max": values[-1], "samples": samples}


def measured(command, expected=None, timeout=60):
    """Isolated child process RSS, not parent cumulative high-water mark."""
    def deadline(signum, frame):
        raise TimeoutError(f"child exceeded {timeout} seconds")
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr, tempfile.TemporaryDirectory() as stats:
        stats_file = Path(stats)/"resource.txt"
        if MEASURE is not None:
            command = [MEASURE, stats_file, *command]
        start = time.perf_counter_ns()
        child = subprocess.Popen([str(x) for x in command], cwd=ROOT,
                                 stdout=stdout, stderr=stderr, start_new_session=True)
        previous = signal.signal(signal.SIGALRM, deadline)
        try:
            signal.setitimer(signal.ITIMER_REAL, timeout)
            _, status, usage = os.wait4(child.pid, 0)
            child.returncode = os.waitstatus_to_exitcode(status)
        except BaseException:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                _, status, _ = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
            except ChildProcessError:
                pass
            raise
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)
        ms = (time.perf_counter_ns() - start) / 1e6
        stdout.seek(0)
        stderr.seek(0)
        out = stdout.read().decode("utf-8")
        if child.returncode:
            raise RuntimeError(f"child failed ({child.returncode}) {command}: {stderr.read()!r}")
        if expected is not None and out != expected:
            raise RuntimeError(f"output mismatch: {out!r} != {expected!r}")
        maxrss = usage.ru_maxrss
        if MEASURE is not None:
            native_ms, native_rss = stats_file.read_text().split()
            ms, maxrss = float(native_ms), int(native_rss)
        rss = maxrss * (1 if sys.platform == "darwin" else 1024)
        return ms, rss, out


def pack_oracle(width, count):
    """Independent Python wire bytes (including CRC), for each native workload."""
    state = 7
    payload = bytearray()
    for i in range(count):
        state = (state * 1664525 + 1013904223) & 0xffffffff
        number = ((state & ((1 << (8*width)) - 1)) - (1 << (8*width-1))
                  if width < 8 else (state - 2147483648)*4294967296 + 123)
        if not i:
            number = -(1 << (8*width-1))
        payload.extend(number.to_bytes(width, "little", signed=True))
    header = struct.pack("<4sB3xI", b"VPK1", width, count)
    crc = zlib.crc32(payload, zlib.crc32(header))
    return header + struct.pack("<I", crc) + payload


def check(command):
    return subprocess.check_output([str(x) for x in command], cwd=ROOT, text=True).strip()


def native_pack(args, tmp, cpp, result):
    baseline = tmp/"baseline"
    baseline.mkdir()
    header = (Path(args.baseline_root)/"runtime/data.hpp").read_bytes() if args.baseline_root else subprocess.check_output(
        ["git", "show", f"{args.baseline_ref}:runtime/data.hpp"], cwd=ROOT)
    (baseline/"data.hpp").write_bytes(header)
    result["pack_baseline"] = {"ref": args.baseline_ref if not args.baseline_root else "provided baseline tree",
                               "data_hpp_sha256": hashlib.sha256(header).hexdigest()}
    result["pack_candidate"] = {"data_hpp_sha256": hashlib.sha256((ROOT/"runtime/data.hpp").read_bytes()).hexdigest()}
    flags = ["-std=c++17", "-O3", "-DNDEBUG"] + (["-march=native"] if args.native_cpu else [])
    result["pack_flags"] = flags
    commands = {}
    for label, location in (("RC2", baseline), ("candidate", ROOT/"runtime")):
        executable = tmp/f"pack-{label}"
        subprocess.run([cpp, *flags, "-I", str(location), str(ROOT/"benchmarks/rc5_pack.cpp"),
                        "-lz", "-o", str(executable)], check=True)
        commands[label] = executable
    rows = []
    rng = random.Random(849)
    for width in (1, 2, 4, 8):
        wire = pack_oracle(width, args.count)
        expected = len(wire), struct.unpack_from("<I", wire, 12)[0]
        row = {"width_bytes": width, "count": args.count, "frame_bytes": expected[0],
               "crc32": expected[1], "wire_sha256": hashlib.sha256(wire).hexdigest(), "engines": {}}
        results = {label: ([], [], []) for label in commands}
        order = list(commands)
        for label in order:
            _, _, out = measured([commands[label], width, args.count, 1])
            parse_pack(out, 1, expected)
        for _ in range(args.batches):
            rng.shuffle(order)
            for label in order:
                _, rss, out = measured([commands[label], width, args.count, args.rounds])
                pack, unpack = parse_pack(out, args.rounds, expected)
                results[label][0].extend(pack)
                results[label][1].extend(unpack)
                results[label][2].append(rss)
        for label, (pack, unpack, rss) in results.items():
            row["engines"][label] = {"pack_ms": summary(pack), "unpack_ms": summary(unpack),
                                     "peak_rss_bytes": summary(rss)}
        rows.append(row)
    result["packed"] = rows


def parse_pack(out, rounds, expected):
    if len(out.splitlines()) != rounds:
        raise RuntimeError("wrong sample count")
    pack, unpack = [], []
    for line in out.splitlines():
        p, u, size, crc = line.split()
        if (int(size), int(crc)) != expected:
            raise RuntimeError("VPK1 wire mismatch")
        if any(not math.isfinite(float(x)) or float(x) < 0 for x in (p, u)):
            raise RuntimeError("invalid duration")
        pack.append(float(p))
        unpack.append(float(u))
    return pack, unpack


def cold_execution(args, tmp, cpp, result):
    from benchmarks.compare import program
    from vanta.bytecode import compile_source
    vm = Path(args.vm)
    if not vm.is_file():
        raise RuntimeError("VVM not built; run make runtime or pass --vm")
    rust = shutil.which("rustc")
    if args.require_rust and not rust:
        raise RuntimeError("rustc unavailable")
    result["rust_status"] = "available" if rust else "unavailable: rustc not found; no timing"
    javac, java = shutil.which("javac"), shutil.which("java")
    if args.require_java and not (javac and java):
        raise RuntimeError("javac/java unavailable")
    result["java_status"] = "available" if javac and java else "unavailable: javac or java not found; no timing"
    result["toolchains"]["VVM"] = check([vm, "--version"])
    cppbin = tmp/"cpp"
    subprocess.run([cpp, "-std=c++17", "-O3", "-DNDEBUG", "-pthread",
                    ROOT/"benchmarks/native_reference.cpp", "-o", cppbin], check=True)
    binaries = {"C++": cppbin}
    if rust:
        result["toolchains"]["Rust"] = check([rust, "--version"])
        rustbin = tmp/"rust"
        subprocess.run([rust, "--edition=2021", "-C", "opt-level=3",
                        ROOT/"benchmarks/native_reference.rs", "-o", rustbin], check=True)
        binaries["Rust"] = rustbin
    commands_extra = {}
    if javac and java:
        # JVM options injected by the environment (for example proxy settings
        # or disabled intrinsics) would skew timings; measure a plain JVM.
        removed = [k for k in ("JAVA_TOOL_OPTIONS", "_JAVA_OPTIONS", "JDK_JAVA_OPTIONS") if os.environ.pop(k, None)]
        result["java_environment_removed"] = removed
        result["toolchains"]["Java"] = subprocess.run([java, "-version"], capture_output=True, text=True,
                                                      check=True).stderr.strip().splitlines()[0]
        classes = tmp/"java"
        subprocess.run([javac, "-d", classes, ROOT/"benchmarks/NativeReference.java"], check=True)
        # Cold process: includes JVM startup and JIT warm-up, like every
        # other engine here includes its own startup.
        commands_extra["Java"] = [java, "-cp", classes, "NativeReference"]
    rng = random.Random(943)
    result["cold_execution"] = []
    for mode, n in (("integer", 20000), ("sort", 2048), ("parallel", 2048)):
        seed = 314159
        source, expected = program(mode, n, seed)
        src = tmp/f"{mode}.vanta"
        src.write_text(source)
        vbc = tmp/f"{mode}.vbc"
        vbc.write_text(compile_source(source))
        measured([vm, "verify", vbc])
        commands = {"AST": [sys.executable, "-m", "vanta", "run", src, "--max-steps", "1000000"],
                    "VVM": [vm, "run", vbc, "--max-steps", "1000000"]}
        for label, binary in binaries.items():
            commands[label] = [binary, mode, n, seed]
        for label, prefix in commands_extra.items():
            commands[label] = [*prefix, mode, n, seed]
        # AOT compilation excluded from process timing. Use the compiler's actual
        # flags rather than attempting to equalize backend code generation.
        aot = tmp/f"{mode}-aot"
        subprocess.run([sys.executable, "-m", "vanta", "aot", src, "-o", aot], cwd=ROOT, check=True,
                       capture_output=True)
        commands["AOT"] = [aot]
        order = list(commands)
        for label in order:
            measured(commands[label], expected)
        rows = {label: ([], []) for label in commands}
        for _ in range(args.rounds * args.batches):
            rng.shuffle(order)
            for label in order:
                ms, rss, _ = measured(commands[label], expected)
                rows[label][0].append(ms)
                rows[label][1].append(rss)
        result["cold_execution"].append(
            {"workload": mode, "count": n, "stdout_sha256": hashlib.sha256(expected.encode()).hexdigest(),
             "engines": {label: {"wall_ms": summary(ms), "peak_rss_bytes": summary(rss)}
                         for label, (ms, rss) in rows.items()}})


def main():
    global MEASURE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, default=31)
    parser.add_argument("--batches", type=int, default=3)
    parser.add_argument("--count", type=int, default=1_000_000)
    parser.add_argument("--baseline-ref", default="v1.0.0-rc2")
    parser.add_argument("--baseline-root", help="RC2 source root (for non-git archives)")
    parser.add_argument("--vm", default=str(ROOT/"runtime/build/vvm"))
    parser.add_argument("--native-cpu", action="store_true", help="native ISA for both VPK1 builds")
    parser.add_argument("--pack-only", action="store_true")
    parser.add_argument("--require-rust", action="store_true")
    parser.add_argument("--require-java", action="store_true")
    parser.add_argument("--output", type=Path, default=ROOT/"benchmarks/rc5-results.json")
    args = parser.parse_args()
    if not (3 <= args.rounds <= 301 and 1 <= args.batches <= 10 and 1 <= args.count <= 1_000_000):
        parser.error("rounds 3..301; batches 1..10; count 1..1000000")
    if not sys.platform.startswith(("linux", "darwin")):
        parser.error("RSS benchmark supports Linux and macOS only")
    cpp = shutil.which(os.environ.get("CXX", "c++"))
    if not cpp:
        parser.error("C++ compiler missing")
    if args.pack_only and (args.require_rust or args.require_java):
        parser.error("--require-rust and --require-java cannot be combined with --pack-only")
    cpu = platform.processor()
    try:
        cpu = next(x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                   if x.startswith("model name"))
    except (OSError, StopIteration):
        pass
    result = {"method": "VPK1 repeated native encode+serialize and validated decode+unpack; RC2/candidate identical generated input and C++ flags; child peak RSS includes all round-trip allocations. Cold execution includes subprocess startup/IO, excludes compilation. Nearest-rank empirical p95/p99; raw samples retained. Fresh native wait4 launcher collects child RSS and cold wall-clock.",
              "platform": platform.platform(), "cpu": cpu, "logical_cpus": os.cpu_count(),
              "toolchains": {"C++": check([cpp, "--version"]).splitlines()[0],
                             "Python": platform.python_version()},
              "rounds_per_batch": args.rounds, "batches": args.batches}
    with tempfile.TemporaryDirectory(prefix="vanta-rc5-") as name:
        tmp = Path(name)
        MEASURE = tmp/"measure"
        subprocess.run([cpp, "-std=c++17", "-O2", ROOT/"benchmarks/rc5_measure.cpp",
                        "-o", MEASURE], check=True)
        native_pack(args, tmp, cpp, result)
        if not args.pack_only:
            cold_execution(args, tmp, cpp, result)
        else:
            result["rust_status"] = result["java_status"] = "not measured: pack-only selected"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(f"validated results: {args.output}")


if __name__ == "__main__":
    main()
