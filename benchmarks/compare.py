"""Reproducible process-latency comparison: Vanta AST, VVM, optional native Rust/C++.

Run from Vanta v0.2 root: python3 benchmarks/compare.py --rounds 11
Rust is compiled and measured only if a real rustc is available. No substituted
or estimated Rust values. Child stdout is checked against a separate oracle.
"""
from __future__ import annotations
import argparse, json, os, platform, random, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source

def values(n, state):
    out=[]
    for _ in range(n):
        state=(state*1664525+1013904223)&0xffffffff
        out.append(state%2000001-1000000)
    return out

def program(mode,n,seed):
    if mode=="integer":
        s=f"""fn main() {{
    var state = {seed};
    var i = 0;
    var sum = 0;
    while i < {n} {{
        state = (state * 1664525 + 1013904223) % 4294967296;
        sum = sum + state % 1000000;
        i = i + 1;
    }}
    print(sum);
}}
"""
        state=seed; expected=0
        for _ in range(n):
            state=(state*1664525+1013904223)&0xffffffff
            expected+=state%1000000
        return s,f"{expected}\n"
    xs=values(n, seed)
    arr=", ".join(map(str,xs))
    if mode=="sort":
        s=f"""fn main() {{
    let xs: List[Int] = [{arr}];
    let sorted = sortInts(xs);
    let middle = sorted[{n//2}];
    print(sorted[0]);
    print(middle);
    print(sorted[{n-1}]);
    print(binarySearch(sorted,middle));
    print(topInts(sorted,5));
}}
"""
        sy=sorted(xs); mid=sy[n//2]
        return s,f"{sy[0]}\n{mid}\n{sy[-1]}\n{sy.index(mid)}\n{list(reversed(sy[-5:]))}\n"
    if mode=="parallel":
        s=f"""fn main() {{
    let xs: List[Int] = [{arr}];
    let squared = parallelSquares(xs);
    var checksum = 0;
    for x in squared {{ checksum = checksum + x; }}
    print(checksum);
    print(squared[0]);
    print(squared[{n-1}]);
}}
"""
        sq=[x*x for x in xs]
        return s,f"{sum(sq)}\n{sq[0]}\n{sq[-1]}\n"
    raise ValueError("unknown workload")

def run(cmd, expected=None):
    t=time.perf_counter_ns()
    result=subprocess.run([str(x) for x in cmd],cwd=ROOT,check=True,capture_output=True,text=True,timeout=60)
    ms=(time.perf_counter_ns()-t)/1e6
    if expected is not None and result.stdout!=expected:
        raise RuntimeError(f"output mismatch for {cmd[0]}: {result.stdout!r} != {expected!r}")
    return ms,result.stdout.strip()

def describe(samples):
    sort=sorted(samples)
    return {"median_ms":round(statistics.median(samples),4),
            "min_ms":round(sort[0],4),"max_ms":round(sort[-1],4),
            "samples_ms":[round(x,4) for x in samples]}

def version(cmd):
    return run([cmd,"--version"])[1].splitlines()[0]

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--rounds",type=int,default=11)
    p.add_argument("--require-rust",action="store_true",help="fail rather than omit Rust if rustc unavailable")
    p.add_argument("--output",type=Path,default=Path("benchmarks/results.json"))
    a=p.parse_args()
    if not 3<=a.rounds<=31:p.error("rounds must be 3..31")
    rust=shutil.which("rustc")
    cpp=shutil.which("g++") or shutil.which("c++")
    if not rust and a.require_rust:p.error("rustc not found; install trusted Rust toolchain, then retry")
    vm=ROOT/"runtime"/"build"/"vvm"
    if not vm.is_file():p.error("VVM not built; execute make runtime first")
    cpu=platform.processor() or "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu=line.split(":",1)[1].strip();break
    except OSError:pass
    result={"method":"process wall-clock ms, includes startup and parsing/loading; VVM precompiled; all outputs verified; native references generate vectors from same seed while Vanta source embeds precomputed vectors. No per-request, RSS, or in-process throughput claim.",
            "platform":platform.platform(),"cpu":cpu,"logical_cpus":os.cpu_count(),"rounds":a.rounds,
            "toolchains":{"Python":platform.python_version(),"VVM":run([vm,"--version"])[1]},
            "rust_status":"available" if rust else "UNAVAILABLE: rustc not present; no Rust timing",
            "compile_ms":{},"workloads":[]}
    with tempfile.TemporaryDirectory(prefix="vanta-benches-") as tmp:
        tmp=Path(tmp); binaries={}
        if cpp:
            binary=tmp/"cpp"
            result["toolchains"]["C++"]=version(cpp)
            result["compile_ms"]["C++"],_=run([cpp,"-std=c++17","-O3","-DNDEBUG","-pthread",ROOT/"benchmarks/native_reference.cpp","-o",binary])
            binaries["C++"]=binary
        if rust:
            binary=tmp/"rust"
            result["toolchains"]["Rust"]=version(rust)
            result["compile_ms"]["Rust"],_=run([rust,"--edition=2021","-C","opt-level=3",ROOT/"benchmarks/native_reference.rs","-o",binary])
            binaries["Rust"]=binary
        for mode,n in (("integer",20000),("sort",2048),("parallel",2048)):
            seed=314159
            source,expected=program(mode,n,seed)
            src=tmp/f"{mode}.vanta";src.write_text(source)
            artifact=tmp/f"{mode}.vbc"
            t=time.perf_counter_ns()
            artifact.write_text(compile_source(source))
            compile_ms=(time.perf_counter_ns()-t)/1e6
            run([vm,"verify",artifact])
            commands={"AST":[sys.executable,"-m","vanta","run",src,"--max-steps","1000000"],
                      "VVM":[vm,"run",artifact,"--max-steps","1000000"]}
            for name,binary in binaries.items():commands[name]=[binary,mode,n,seed]
            for cmd in commands.values():run(cmd,expected) # warm-up/verification
            samples={name:[] for name in commands}
            order=list(commands)
            rng=random.Random(849)
            for _ in range(a.rounds):
                rng.shuffle(order)
                for name in order:
                    elapsed,_=run(commands[name],expected)
                    samples[name].append(elapsed)
            results={name:describe(s) for name,s in samples.items()}
            result["workloads"].append({"name":mode,"count":n,"seed":seed,"expected_stdout":expected,
                                        "vanta_compile_ms":round(compile_ms,4),"timings":results})
            print(f"{mode:10} {n:6} | "+" | ".join(f"{name}: {data['median_ms']:.3f} ms" for name,data in results.items()),flush=True)
    a.output.parent.mkdir(parents=True,exist_ok=True)
    a.output.write_text(json.dumps(result,indent=2)+"\n")
    print(result["rust_status"],flush=True)
    print(f"Saved {a.output}",flush=True)

if __name__=="__main__":main()
