"""Same runtime input recurrence, both standalone executables compiled -O3 -flto -march=native."""
from pathlib import Path
import sys, subprocess, tempfile, statistics, time, random, json
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from vanta.aot import build_native
source="""fn main() {
 let n=argInt(0); var state=argInt(1); var i=0; var sum=0;
 while i<n {
   state=(state*1664525+1013904223)%4294967296;
   sum=sum+state%1000000;
   i=i+1;
 }
 print(sum);
}"""
def main():
    n=200000; seed=314159;state=seed;total=0
    for _ in range(n):
        state=(state*1664525+1013904223)&0xffffffff;total+=state%1000000
    expected=f"{total}\n"
    samples={"Vanta AOT":[],"C++ -O3":[]}
    with tempfile.TemporaryDirectory() as td:
        t=Path(td); v=build_native(source,t/"vanta",native_cpu=True)
        c=t/"cpp"
        subprocess.run(["g++","-std=c++17","-O3","-flto","-march=native","-DNDEBUG","-pthread",str(ROOT/"benchmarks/native_reference.cpp"),"-o",str(c)],check=True)
        commands={"Vanta AOT":[str(v),str(n),str(seed)],"C++ -O3":[str(c),"integer",str(n),str(seed)]}
        def execute(name):
            stamp=time.perf_counter_ns()
            r=subprocess.run(commands[name],capture_output=True,text=True,check=True,timeout=5)
            assert r.stdout==expected
            return (time.perf_counter_ns()-stamp)/1e6
        for name in commands:execute(name)
        names=list(commands); rng=random.Random(470)
        for _ in range(15):
            rng.shuffle(names)
            for name in names:samples[name].append(execute(name))
    result={"method":"process wall-clock latency; native precompiled; same runtime arguments; outputs verified; C++ uses uint32 wrapping, AOT checked signed Int semantics",
             "iterations":n,"expected":expected,"timing_ms":{k:{"median":statistics.median(v),"samples":v} for k,v in samples.items()}}
    (ROOT/"benchmarks"/"aot-process-results.json").write_text(json.dumps(result,indent=2)+"\n")
    print(json.dumps({"workload":n,"median_ms":{k:v["median"] for k,v in result["timing_ms"].items()}},indent=2))
if __name__=="__main__":main()
