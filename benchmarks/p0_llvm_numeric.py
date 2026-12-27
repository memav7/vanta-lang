"""Interleaved checked numeric call/Float loops; C++ baseline has no fuel."""
import ctypes as C
import json
import os
import platform
import random
import shutil
import statistics
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source
from vanta.embed import Program, Limits
from vanta.llvm_scalar import Kernel, build_shared, llvm_library

def same(a,b):
    if type(a) is float:return type(b) is float and struct.pack("!d",a)==struct.pack("!d",b)
    return a==b

def main():
    source=(ROOT/"examples/p0_llvm_numeric.vanta").read_text()
    n=100_000;fuel=10_000_000
    rng=random.Random(2219);report={}
    cxx=os.environ.get("CXX","c++")
    with tempfile.TemporaryDirectory() as work:
        work=Path(work);reference=work/"reference.so"
        cpp_flags=["-shared","-fPIC","-O2","-std=c++17","-ffp-contract=off","-I",str(ROOT/"runtime")]
        subprocess.run([cxx,*cpp_flags,str(ROOT/"benchmarks/p0_llvm_numeric_reference.cpp"),"-o",str(reference)],check=True)
        cpp=C.CDLL(str(reference))
        with Program(compile_source(source).encode()) as vm:
            for name,result_type in [("callSum",C.c_int64),("floatFold",C.c_double)]:
                target=work/(name+".so")
                start=time.perf_counter_ns();build_shared(source,name,target)
                compile_ms=(time.perf_counter_ns()-start)/1e6
                kernel=Kernel(target,1)
                func=getattr(cpp,name)
                func.argtypes=[C.c_int64,C.POINTER(result_type)];func.restype=C.c_int
                def cxx_call():
                    out=result_type();status=func(n,C.byref(out))
                    assert status==0
                    return out.value
                calls={"vm":lambda:vm.invoke(name,n,limits=Limits(steps=fuel)).value,
                       "llvm":lambda:kernel.invoke(n,steps=fuel),"cpp":cxx_call}
                expected=calls["vm"]()
                for call in calls.values():
                    for _ in range(3):assert same(call(),expected)
                samples={name:[] for name in calls}
                for _ in range(9):
                    order=list(calls);rng.shuffle(order)
                    for variant in order:
                        begin=time.perf_counter_ns();result=calls[variant]()
                        samples[variant].append((time.perf_counter_ns()-begin)/1e6)
                        assert same(result,expected)
                medians={name:statistics.median(x) for name,x in samples.items()}
                report[name]={"checksum":expected,"compile_ms":compile_ms,"samples_ms":samples,
                              "median_ms":medians,"llvm_vs_vm":medians["vm"]/medians["llvm"],
                              "llvm_vs_cpp":medians["cpp"]/medians["llvm"]}
        version=subprocess.check_output([cxx,"--version"],text=True).splitlines()[0]
    print(json.dumps({"platform":platform.platform(),"llvm":llvm_library(),"cpp":version,
        "cpp_flags":["-shared","-fPIC","-O2","-std=c++17","-ffp-contract=off"],
        "input":n,"steps":fuel,"workloads":report,
        "rust":"not measured: rustc absent" if not shutil.which("rustc") else "not included",
        "note":"Warm Python/ctypes host calls, nine interleaved repetitions per case; compilation excluded. VM and LLVM have fuel; C++ baseline checks arithmetic but has no fuel or guest stack accounting. Results are kernel-specific, not general language rankings."},indent=2))
if __name__=="__main__":main()
