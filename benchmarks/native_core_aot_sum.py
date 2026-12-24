"""Matched checked AOT Int sum microbenchmark: exact baseline vs candidate.

Builds generated C++ with the same flags on both trees. Timings exclude
compiler startup, process startup, fixture creation, and stdout; the timed
region invokes real generated functions including Vanta frame and fuel checks.
A direct checked C++ loop is a narrow reference, not a language-wide ranking.
"""
import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = """
fn forward(xs:List[Int], initial:Int)->Int {
    var total=initial;for x in xs {total=total+x;}return total;
}
fn reverse(xs:List[Int], initial:Int)->Int {
    var total=initial;for x in xs {total=x+total;}return total;
}
fn main(){}
"""

HARNESS = r'''
#undef main
#include <chrono>
#include <random>
#include <iostream>
#include <iomanip>
using I=va::I;
using Function=I(*)(const va::L&,I);
#if defined(__GNUC__) || defined(__clang__)
#define NOINLINE __attribute__((noinline))
#else
#define NOINLINE
#endif
NOINLINE I forward(const va::L& xs,I initial){return vf_forward(xs,initial);}
NOINLINE I reverse(const va::L& xs,I initial){return vf_reverse(xs,initial);}
// Direct C++ reference: ordered checked Int arithmetic, no language fuel
// or frame accounting. Same compiler and hardware flags as generated code.
NOINLINE I cpp_checked(const va::L& xs,I initial){
    I total=initial;
    for(I x:xs){
        I next;
        if(__builtin_add_overflow(total,x,&next))throw std::runtime_error("overflow");
        total=next;
    }
    return total;
}
int main(int argc,char**argv){
    if(argc!=4)return 2;
    const std::string mode(argv[1]),variant(argv[2]);
    const auto passes=std::stoul(argv[3]);
    const std::size_t n=mode=="tiny"?16:90000;
    std::mt19937_64 rng(469);
    std::vector<I> values(n);
    for(auto& x:values)x=static_cast<I>(rng()%200001)-100000;
    if(mode=="wide_early"){values[0]=I(1)<<55;values[1]=-(I(1)<<55);}
    if(mode=="wide_late"){values[n-8]=I(1)<<55;values[n-7]=-(I(1)<<55);}
    if(mode=="wide_dense")for(std::size_t offset=100;offset+1<n;offset+=4096){
        values[offset]=I(1)<<60;values[offset+1]=-(I(1)<<60);
    }
    const va::L xs(std::move(values));
    Function fn=variant=="cpp"?cpp_checked:mode=="reverse"?reverse:forward;
    // Fixture verification outside timed region.
    const auto expected=cpp_checked(xs,-17);
    std::uint64_t expected_checksum=0;
    for(unsigned j=0;j<passes;++j)expected_checksum+=std::uint64_t(expected+I(j%7));
    std::uint64_t checksum=0;
    const auto t0=std::chrono::steady_clock::now();
    for(unsigned j=0;j<passes;++j){
        // Memory clobber and no-inline wrappers prevent invariant hoisting
        // across measurements of the same immutable fixture.
        asm volatile("" ::: "memory");
        va::fuel=10'000'000;
        checksum+=static_cast<std::uint64_t>(fn(xs,-17+I(j%7)));
    }
    const auto t1=std::chrono::steady_clock::now();
    if(checksum!=expected_checksum||va::depth!=0)return 3;
    const double elapsed=std::chrono::duration<double,std::milli>(t1-t0).count();
    std::cout<<std::setprecision(12)<<elapsed<<" "<<checksum<<"\n";
}
'''


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline-ref", default="491f80b6d6d7dbd816d4a6b1190aecb5b21777f7")
    p.add_argument("--rounds", type=int, default=9)
    p.add_argument("--native-cpu", action="store_true")
    p.add_argument("--output", type=Path, default=ROOT/"benchmarks/native-core-aot-sum-results.json")
    a = p.parse_args()
    if a.rounds<3:
        p.error("at least 3 rounds required")
    cxx=shutil.which("g++") or shutil.which("c++")
    if not cxx:
        p.error("C++ compiler missing")
    ref=subprocess.check_output(["git","rev-parse",a.baseline_ref],cwd=ROOT,text=True).strip()
    flags=["-std=c++17","-O3","-flto","-DNDEBUG","-pthread"]
    if a.native_cpu:
        flags.append("-march=native")
    report={"baseline_ref":ref,"compiler":subprocess.check_output([cxx,"--version"],text=True).splitlines()[0],
        "flags":flags+["-lz"],"platform":platform.platform(),"logical_cpus":os.cpu_count(),
        "rounds":a.rounds,"method":"in-process generated AOT calls with checked fuel and frame; direct C++ checked-loop reference has no guest accounting; exclude startup, fixture, and I/O; alternating randomized process order; wall time; verify every result checksum; no RSS claim",
        "workloads":{},"source_hashes":{}}
    with tempfile.TemporaryDirectory(prefix="vanta-aot-sum-") as d:
        root=Path(d);baseline=root/"baseline";baseline.mkdir()
        archive=subprocess.check_output(["git","archive",ref],cwd=ROOT)
        subprocess.run(["tar","-xf","-","-C",str(baseline)],input=archive,check=True)
        execs={}
        for name,tree in [("baseline",baseline),("candidate",ROOT)]:
            generated=subprocess.check_output([sys.executable,"-c","import sys; from vanta.aot import emit_cpp; print(emit_cpp(sys.stdin.read()))"],input=SOURCE,text=True,cwd=tree)
            src=root/(name+".cpp")
            src.write_text("#define main generated_main\n"+generated+HARNESS)
            executable=root/(name+"-program")
            subprocess.run([cxx,*flags,"-I",str(tree/"runtime"),str(src),"-o",str(executable),"-lz"],check=True,timeout=120)
            execs[name]=executable
            report["source_hashes"][name]={"vanta/aot.py":digest(tree/"vanta/aot.py"),"runtime/aot.hpp":digest(tree/"runtime/aot.hpp"),"generated_cpp_sha256":hashlib.sha256(generated.encode()).hexdigest()}
        rng=random.Random(119)
        for name,passes,n in [("forward",512,90000),("reverse",512,90000),
                ("wide_early",512,90000),("wide_late",512,90000),("wide_dense",512,90000),("tiny",2000000,16)]:
            commands={"baseline":[str(execs["baseline"]),name,"vanta",str(passes)],
                      "candidate":[str(execs["candidate"]),name,"vanta",str(passes)],
                      "cpp":[str(execs["candidate"]),name,"cpp",str(passes)]}
            checksums=set()
            def measure(cmd):
                ms,checksum=subprocess.check_output(cmd,text=True,timeout=30).split()
                checksums.add(checksum)
                return float(ms)
            for c in commands.values():
                measure(c)
            samples={variant:[] for variant in commands}
            order=list(commands)
            for _ in range(a.rounds):
                rng.shuffle(order)
                for variant in order:
                    samples[variant].append(measure(commands[variant]))
            assert len(checksums)==1, (name,checksums)
            metrics={k:{"median_ms":statistics.median(v),"samples_ms":v} for k,v in samples.items()}
            report["workloads"][name]={"elements":n,"passes":passes,"checksum":checksums.pop(),
                "metrics":metrics,"candidate_speedup":metrics["baseline"]["median_ms"]/metrics["candidate"]["median_ms"],
                "candidate_vs_cpp_speedup":metrics["cpp"]["median_ms"]/metrics["candidate"]["median_ms"]}
            print(name, {k:round(v["median_ms"],3) for k,v in metrics.items()},flush=True)
    a.output.write_text(json.dumps(report,indent=2)+"\n")


if __name__=="__main__":
    main()
