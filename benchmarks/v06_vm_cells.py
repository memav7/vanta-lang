"""Exact V0.5/V0.6 VVM comparison using the same VBC 2 artifact.

Run from release directory with:
    python3 benchmarks/v06_vm_cells.py --v05-root /path/to/vanta-v0.5

Both engines are built with the same C++17/O2 flags. A tiny native runner forks
and waits on each actual VM process; wait4 measures child RSS (KiB Linux, bytes
macOS) without the Python launcher's larger memory high-water effect. Sort work,
bytecode load/verify, VM initialization and process startup are all included.
"""
from pathlib import Path
import argparse
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.bytecode import compile_source

RUNNER = r'''
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/resource.h>
#include <unistd.h>
#include <chrono>
#include <iostream>
int main(int argc,char** argv){
    if(argc<2)return 2;
    auto start=std::chrono::steady_clock::now();
    pid_t pid=fork();
    if(pid<0)return 3;
    if(pid==0){execv(argv[1],argv+1);_exit(127);}
    struct rusage usage{};int status=0;
    if(wait4(pid,&status,0,&usage)!=pid)return 4;
    auto ms=std::chrono::duration<double,std::milli>(
        std::chrono::steady_clock::now()-start).count();
    long long rss=usage.ru_maxrss;
#ifndef __APPLE__
    rss*=1024;
#endif
    std::cerr<<"metrics "<<ms<<" "<<rss<<"\n";
    return WIFEXITED(status)?WEXITSTATUS(status):5;
}
'''

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--v05-root",required=True,type=Path)
    ap.add_argument("--rounds",type=int,default=9)
    ap.add_argument("--output",type=Path,default=ROOT/"benchmarks/v06-vm-cell-results.json")
    args=ap.parse_args()
    baseline=args.v05_root.resolve();assert (baseline/"runtime/execute.cpp").is_file()
    if args.rounds<3 or args.rounds>101:ap.error("rounds must be 3..101")
    cxx=os.environ.get("CXX","g++")
    rng=random.Random(16467)
    values=[rng.randrange(-1000000,1000000) for _ in range(4000)]
    count=200
    # Retain all arrays as simultaneous live immutable values. Distinct named
    # locals are not aliased output: sortInts allocates one sorted list/call.
    source="fn main(){let input=["+",".join(map(str,values))+"];\n"
    source+="".join(f"let sorted{i}=sortInts(input);\n" for i in range(count))
    # Inspect all arrays after construction so their contents remain live.
    source+="var checksum=0;\n"+"".join(f"checksum=checksum+sorted{i}[{i}];\n" for i in range(count))
    source+="print(checksum);}"
    expected=str(sum(sorted(values)[:count]))+"\n"
    flags=["-std=c++17","-O2","-DNDEBUG","-pthread"]
    reports={}; cell_sizes={}
    with tempfile.TemporaryDirectory() as directory:
        tmp=Path(directory);artifact=tmp/"work.vbc"
        artifact.write_text(compile_source(source),encoding="utf8")
        runner=tmp/"runner"
        subprocess.run([cxx,*flags,"-x","c++","-","-o",str(runner)],input=RUNNER,text=True,check=True)
        for label,repo in (("v0.5",baseline),("v0.6",ROOT)):
            out=tmp/label
            runtime=repo/"runtime"
            libs=["-lz"] if label=="v0.6" else []
            subprocess.run([cxx,*flags,*(str(runtime/name) for name in ("main.cpp","verify.cpp","execute.cpp")),
                            *libs,"-o",str(out)],check=True)
            # Compile the actual cell definition in its translation unit (no
            # guessed layout). This works for the pre-v0.6 private cell too.
            probe=tmp/("probe-"+label)
            snippet='#include <iostream>\n#include "execute.cpp"\nint main(){std::cout<<sizeof(vvm::Value)<<"\\n";}\n'
            subprocess.run([cxx,"-std=c++17","-O0","-pthread","-I",str(runtime),"-x","c++","-",
                            *libs,"-o",str(probe)],input=snippet,text=True,check=True)
            cell_sizes[label]=int(subprocess.check_output([str(probe)],text=True))
            reports[label]=[]
        def once(label):
            completed=subprocess.run([str(runner),str(tmp/label),"run",str(artifact),"--max-steps","100000000",
                                      "--allocation-mib","256"],check=True,capture_output=True,text=True,timeout=15)
            if completed.stdout!=expected:raise RuntimeError("VM checksum mismatch")
            _,ms,rss=completed.stderr.strip().split()
            return {"execution_ms":float(ms),"peak_rss_bytes":int(rss)}
        for label in reports:once(label)
        order=random.Random(1606)
        for _ in range(args.rounds):
            names=list(reports);order.shuffle(names)
            for label in names:reports[label].append(once(label))
    result={"workload":"same VBC 2: create 200 independently sorted immutable arrays of 4000 signed integers, then inspect all arrays; process startup/load/verify/execute included",
            "expected_checksum":int(expected),"rounds":args.rounds,"cell_bytes":cell_sizes,
            "compiler":subprocess.check_output([cxx,"--version"],text=True).splitlines()[0],
            "platform":platform.platform(),"build_flags":flags,"results":{}}
    for label,rows in reports.items():
        result["results"][label]={"median_execution_ms":statistics.median(r["execution_ms"] for r in rows),
                                  "median_peak_rss_bytes":int(statistics.median(r["peak_rss_bytes"] for r in rows)),
                                  "samples":rows}
    args.output.write_text(json.dumps(result,indent=2)+"\n",encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k!="results"},indent=2))
    for label,row in result["results"].items():
        print(label,row["median_execution_ms"],"ms",row["median_peak_rss_bytes"],"RSS bytes")

if __name__=="__main__":main()
