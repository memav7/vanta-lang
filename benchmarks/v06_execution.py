"""End-to-end actual v0.5 vs v0.6 native AOT, exact same source programs.
Run with --v05-root /path/to/extracted/vanta-v0.5.
A small native launcher forks/execs the workload, measures monotonic time
and per-child wait4 max RSS (not Python launcher's inherited memory).
"""
import argparse,json,random,statistics,subprocess,sys,tempfile,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PROBE=r'''
#include <sys/types.h>
#include <sys/wait.h>
#include <sys/resource.h>
#include <unistd.h>
#include <chrono>
#include <cstdio>
#include <cerrno>
int main(int argc,char**argv){
    if(argc<2)return 2;
    auto t=std::chrono::steady_clock::now();
    pid_t child=fork();
    if(child==0){execv(argv[1],argv+1);_exit(127);}
    if(child<0)return 2;
    int st;struct rusage u{};pid_t r;
    do {r=wait4(child,&st,0,&u);}while(r<0&&errno==EINTR);
    if(r<0||!WIFEXITED(st)||WEXITSTATUS(st))return 3;
    double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count();
    unsigned long long rss=u.ru_maxrss;
#if !defined(__APPLE__)
    rss*=1024;
#endif
    std::fprintf(stderr,"VANTA_BENCH %.9f %llu\n",ms,rss);
}'''
REDUCE="""fn squares(xs:List[Int])->Int{
    var total=0;for x in xs {total=total+x*x;}return total;
}
fn main(){
    let xs=argInts();var out=0;var i=0;
    while i<45 {out=out+squares(xs); i=i+1;}
    print(out);
}"""
TEXT="""fn walk(s:String,n:Int)->Int {
    if n==0 {return len(s);}
    let snapshot=s;
    let subtotal=walk(snapshot,n-1);
    if s==snapshot {return subtotal+1;}
    return 0;
}
fn main(){
    var s="abcdefghijklmnop";var i=0;
    while i<argInt(0){s=s+s;i=i+1;}
    var total=0;i=0;
    while i<8 {total=total+walk(s,70);i=i+1;}
    print(total);
}"""
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--v05-root",type=Path,required=True)
    ap.add_argument("--rounds",type=int,default=9);ap.add_argument("--output",type=Path,default=ROOT/"benchmarks/v06-execution-results.json")
    args=ap.parse_args();assert args.rounds>=3
    baseline=args.v05_root.resolve();cxx=shutil.which("g++") or shutil.which("c++")
    rng=random.Random(603);xs=[rng.randint(-30000,30000) for _ in range(90000)]
    workloads={
        "automatic_square_reduction":(REDUCE,[str(x) for x in xs],str(45*sum(x*x for x in xs))+"\n"),
        "recursive_text_snapshots":(TEXT,["15"],str(8*(16*2**15+70))+"\n"),
    }
    report={"method":"native probe child wall time includes fork/exec, CLI input parsing and stdout; child wait4 high-water RSS; nine shuffled measured trials by default; verified checksums; exact prior-release source built with same flags; input generation excluded",
            "compiler":subprocess.check_output([cxx,"--version"],text=True).splitlines()[0],"rounds":args.rounds,"workloads":{}}
    with tempfile.TemporaryDirectory() as d:
        t=Path(d);probe=t/"probe";(t/"probe.cpp").write_text(PROBE)
        subprocess.run([cxx,"-std=c++17","-O2",str(t/"probe.cpp"),"-o",str(probe)],check=True)
        for name,(src,argv,expected) in workloads.items():
            source=t/(name+".vanta");source.write_text(src)
            commands={}
            for version,root in [("v0.5",baseline),("v0.6",ROOT)]:
                exe=t/(name+version)
                subprocess.run([sys.executable,"-m","vanta","aot",str(source),"-o",str(exe),"--native-cpu","--cxx",cxx],cwd=root,check=True)
                commands[version]=[str(probe),str(exe),*argv]
            def measure(cmd):
                p=subprocess.run(cmd,capture_output=True,text=True,check=True,timeout=30)
                assert p.stdout==expected,p.stdout
                line=p.stderr.splitlines()[-1].split();assert line[0]=="VANTA_BENCH",p.stderr
                return {"ms":float(line[1]),"peak_rss_bytes":int(line[2])}
            samples={v:[] for v in commands}
            for cmd in commands.values():measure(cmd)
            order=list(commands)
            for _ in range(args.rounds):
                rng.shuffle(order)
                for v in order:samples[v].append(measure(commands[v]))
            metrics={v:{"median_ms":statistics.median([x["ms"] for x in s]),"median_peak_rss_bytes":statistics.median([x["peak_rss_bytes"] for x in s]),"samples":s} for v,s in samples.items()}
            report["workloads"][name]={"expected":expected.strip(),"parameters":({"elements":len(xs),"passes":45} if "reduction" in name else {"text_bytes":16*2**15,"depth":70,"passes":8}),"metrics":metrics}
            print(name,{v:{k:x for k,x in q.items() if k!="samples"} for v,q in metrics.items()},flush=True)
    args.output.write_text(json.dumps(report,indent=2)+"\n")
if __name__=="__main__":main()
