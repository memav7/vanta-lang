"""Adaptive checked AOT reduction, matched time and process RSS benchmark.

Reuses the original native-core fixtures, adds an adversarial all-wide
fixture, and records optional Rust checked-add reference on exact same arrays.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile

from native_core_aot_sum import ROOT, SOURCE, HARNESS, digest
import rc5_run

BODY = HARNESS.replace(
    '    const va::L xs(std::move(values));',
    '''    if(mode=="all_wide")for(std::size_t offset=0;offset+1<n;offset+=2){
        values[offset]=I(1)<<60;values[offset+1]=-(I(1)<<60);
    }
    if(variant=="dump"){for(I x:values)std::cout<<x<<"\\n";return 0;}
    const va::L xs(std::move(values));'''
)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline-ref", default="43ece0998605cca62ab8a7a798062d6c2a91439b")
    p.add_argument("--rounds", type=int, default=9)
    p.add_argument("--native-cpu", action="store_true")
    p.add_argument("--require-rust", action="store_true")
    p.add_argument("--output",type=Path,default=ROOT/"benchmarks/p0-dense-sum-results.json")
    a=p.parse_args()
    if not 3<=a.rounds<=101: p.error("rounds must be 3..101")
    if not sys.platform.startswith(("linux","darwin")): p.error("RSS measurement supports Linux or macOS")
    cxx=shutil.which("g++") or shutil.which("c++")
    rust=shutil.which("rustc")
    if not cxx or (a.require_rust and not rust): p.error("required compiler missing")
    ref=subprocess.check_output(["git","rev-parse",a.baseline_ref],cwd=ROOT,text=True).strip()
    flags=["-std=c++17","-O3","-flto","-DNDEBUG","-pthread"]
    rust_flags=["-C","opt-level=3","-C","overflow-checks=yes"]
    if a.native_cpu:
        flags.append("-march=native")
        rust_flags.extend(["-C","target-cpu=native"])
    report={
        "baseline_ref":ref, "compiler":subprocess.check_output([cxx,"--version"],text=True).splitlines()[0],
        "flags":flags+["-lz"],"platform":platform.platform(),"logical_cpus":os.cpu_count(),
        "rounds":a.rounds,"method":"Matched checked prefix reductions, exact prior and current generated AOT with frame and fuel; C++ and optional Rust references with ordered checked_add only; wall time within guest loop, exclude startup, fixture creation, compile and I/O. Fresh native wait4 launcher captures whole-process peak RSS and cold wall time (fixture included). RSS is not incremental allocation, memory peaks include stdlib/runtime/fixture and process startup. Rust loads exact dumped array from text outside the timed loop; its process memory profile therefore may differ. Every repeated sample verifies checksum; interleaved randomized order on shared host; no broader language claim.",
        "rust_status":"not measured: rustc not found" if not rust else subprocess.check_output([rust,"--version"],text=True).strip(),
        "rust_flags":rust_flags if rust else None,"workloads":{},"source_hashes":{}}
    with tempfile.TemporaryDirectory(prefix="vanta-p0-dense-") as d:
        root=Path(d);baseline=root/"baseline";baseline.mkdir()
        subprocess.run(["tar","-xf","-","-C",str(baseline)],input=subprocess.check_output(["git","archive",ref],cwd=ROOT),check=True)
        launcher=root/"measure"
        subprocess.run([cxx,"-std=c++17","-O2",str(ROOT/"benchmarks/rc5_measure.cpp"),"-o",str(launcher)],check=True)
        rc5_run.MEASURE=launcher
        execs={}
        for name,tree in [("baseline",baseline),("candidate",ROOT)]:
            generated=subprocess.check_output([sys.executable,"-c","import sys; from vanta.aot import emit_cpp; print(emit_cpp(sys.stdin.read()))"],input=SOURCE,text=True,cwd=tree)
            src=root/(name+".cpp");src.write_text("#define main generated_main\n"+generated+BODY)
            executable=root/(name+"-program")
            subprocess.run([cxx,*flags,"-I",str(tree/"runtime"),str(src),"-o",str(executable),"-lz"],check=True,timeout=120)
            execs[name]=executable
            report["source_hashes"][name]={"vanta/aot.py":digest(tree/"vanta/aot.py"),"runtime/aot.hpp":digest(tree/"runtime/aot.hpp"),"generated_cpp_sha256":hashlib.sha256(generated.encode()).hexdigest()}
        if rust:
            rust_exec=root/"rust-reference"
            subprocess.run([rust,*rust_flags,str(ROOT/"benchmarks/p0_dense_reference.rs"),"-o",str(rust_exec)],check=True,timeout=120)
        rng=random.Random(119)
        for name,passes,n in [(x,512,90000) for x in ("forward","reverse","wide_early","wide_late","wide_dense","all_wide")]+[("tiny",2000000,16)]:
            commands={k:[str(execs[k]),name,"vanta",str(passes)] for k in ("baseline","candidate")}
            commands["cpp"]=[str(execs["candidate"]),name,"cpp",str(passes)]
            if rust:
                fixture=root/(name+".txt")
                with fixture.open("w") as out: subprocess.run([str(execs["candidate"]),name,"dump","1"],stdout=out,check=True)
                commands["rust"]=[str(rust_exec),str(fixture),str(passes)]
            checksums=set()
            def measure(cmd):
                cold_ms,rss,out=rc5_run.measured(cmd,timeout=30)
                ms,checksum=out.split()
                checksums.add(checksum)
                return {"loop_ms":float(ms),"child_ms":cold_ms,"peak_rss_bytes":rss}
            for cmd in commands.values(): measure(cmd)
            samples={k:[] for k in commands}
            order=list(commands)
            for _ in range(a.rounds):
                rng.shuffle(order)
                for k in order:samples[k].append(measure(commands[k]))
            if len(checksums)!=1: raise RuntimeError(f"{name}: checksum mismatch: {checksums}")
            metrics={k:{"samples":v,**{"median_"+field:statistics.median(row[field] for row in v) for field in v[0]}} for k,v in samples.items()}
            report["workloads"][name]={"elements":n,"passes":passes,"checksum":checksums.pop(),"metrics":metrics,
                "candidate_speedup":metrics["baseline"]["median_loop_ms"]/metrics["candidate"]["median_loop_ms"],
                "candidate_vs_cpp_speedup":metrics["cpp"]["median_loop_ms"]/metrics["candidate"]["median_loop_ms"]}
            print(name,{k:{"ms":round(v["median_loop_ms"],3),"RSS KiB":v["median_peak_rss_bytes"]/1024} for k,v in metrics.items()},flush=True)
    a.output.write_text(json.dumps(report,indent=2)+"\n")

if __name__=="__main__":main()
