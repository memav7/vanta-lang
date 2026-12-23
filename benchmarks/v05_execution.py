"""Real Vanta v0.4/v0.5 AOT process latency and max RSS; native controls.
USAGE: python3 benchmarks/v05_execution.py --v04-root /path/to/vanta-v0.4
Both build commands use same host compiler and -O3 -flto -march=native.
Peak RSS from wait4, Linux KiB / macOS bytes. Includes loading and argument parsing.
"""
import argparse, json, os, random, shutil, statistics, subprocess, sys, tempfile,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
SOURCE="""fn walk(xs:List[Int],depth:Int)->Int {
    if depth==0 { return xs[0]; }
    let snapshot=xs;
    let sub=walk(snapshot,depth-1);
    return sub+xs[depth%len(xs)];
}
fn main() {
    let xs=argInts(); var i=0; var total=0;
    while i<8 { total=total+walk(xs,70); i=i+1; }
    print(total);
}
"""
CPP=r'''
#include <vector>
#include <cstdint>
#include <cstdio>
#include <charconv>
#include <cstring>
#include <cstdlib>
using V=std::vector<int64_t>;
int64_t checked(int64_t a,int64_t b){int64_t r;if(__builtin_add_overflow(a,b,&r))std::abort();return r;}
__attribute__((noinline)) int64_t walk(const V& xs,int d){
    if(d==0)return xs[0];
    const auto& snapshot=xs;
    auto sub=walk(snapshot,d-1);
    return checked(sub,xs[d%xs.size()]);
}
int main(int argc,char**argv){
    if(argc<2||argc>100001)return 2;
    V xs;xs.reserve(argc-1);
    for(int i=1;i<argc;i++){
        int64_t x=0;const auto e=argv[i]+std::strlen(argv[i]);
        auto r=std::from_chars(argv[i],e,x);if(r.ec!=std::errc{}||r.ptr!=e)return 2;
        xs.push_back(x);
    }
    int64_t total=0;for(int i=0;i<8;i++)total=checked(total,walk(xs,70));
    std::printf("%lld\n",static_cast<long long>(total));
}'''
RUST=r'''
#[inline(never)]
fn walk(xs:&[i64],d:usize)->i64 {
    if d==0 {return xs[0]}
    let snapshot=xs;
    walk(snapshot,d-1).checked_add(xs[d%xs.len()]).unwrap()
}
fn main(){
    let xs:Vec<i64>=std::env::args().skip(1).map(|s|s.parse::<i64>().unwrap()).collect();
    assert!(!xs.is_empty() && xs.len()<=100000);
    let mut total=0i64;
    for _ in 0..8 { total=total.checked_add(walk(&xs,70)).unwrap(); }
    println!("{}",total);
}'''
def main():
    p=argparse.ArgumentParser();p.add_argument("--v04-root",type=Path,required=True)
    p.add_argument("--rounds",type=int,default=9);p.add_argument("--count",type=int,default=50000)
    p.add_argument("--output",type=Path,default=ROOT/"benchmarks/v05-execution-results.json")
    args=p.parse_args();assert 71<=args.count<=100000 and args.rounds>=3
    v04=args.v04_root.resolve()
    assert (v04/"vanta/aot.py").is_file()
    rng=random.Random(717);xs=[rng.randint(-30000,30000) for _ in range(args.count)]
    expected=str(8*sum(xs[:71]))+"\n"
    values=[str(x) for x in xs]
    cxx=shutil.which("g++") or shutil.which("c++")
    with tempfile.TemporaryDirectory() as d:
        t=Path(d);source=t/"work.vanta";source.write_text(SOURCE)
        commands={}
        for name,root in [("Vanta 0.4 AOT",v04),("Vanta 0.5 AOT",ROOT)]:
            binary=t/("v04" if root==v04 else "v05")
            subprocess.run([sys.executable,"-m","vanta","aot",str(source),"-o",str(binary),"--native-cpu","--cxx",cxx],cwd=root,check=True)
            commands[name]=[str(binary),*values]
        (t/"ref.cpp").write_text(CPP)
        subprocess.run([cxx,"-std=c++17","-O3","-flto","-march=native","-DNDEBUG",str(t/"ref.cpp"),"-o",str(t/"cpp")],check=True)
        commands["C++ borrowed vector"]=[str(t/"cpp"),*values]
        rust=shutil.which("rustc")
        if rust:
            (t/"ref.rs").write_text(RUST)
            subprocess.run([rust,"--edition=2021","-C","opt-level=3","-C","target-cpu=native","-C","lto=fat",str(t/"ref.rs"),"-o",str(t/"rust")],check=True)
            commands["Rust borrowed slice"]=[str(t/"rust"),*values]
        def sample(cmd):
            with tempfile.TemporaryFile() as out:
                start=time.perf_counter_ns()
                pid=os.posix_spawn(cmd[0],cmd,os.environ,file_actions=[(os.POSIX_SPAWN_DUP2,out.fileno(),1)])
                _,status,usage=os.wait4(pid,0)
                ms=(time.perf_counter_ns()-start)/1e6
                out.seek(0)
                assert os.waitstatus_to_exitcode(status)==0 and out.read().decode()==expected
                rss_bytes=usage.ru_maxrss*(1 if sys.platform=="darwin" else 1024)
                return {"ms":ms,"peak_rss_bytes":rss_bytes}
        results={n:[] for n in commands}
        for cmd in commands.values():sample(cmd)
        order=list(commands)
        for _ in range(args.rounds):
            rng.shuffle(order)
            for n in order:results[n].append(sample(commands[n]))
        report={"method":"fresh process wall clock and wait4 ru_maxrss; 50K CLI values by default; depth 70, eight traversals; verified identical stdout; C++/Rust borrow input instead of owning snapshot, no Vanta instruction accounting; all native compiled before timing",
                "elements":len(xs),"depth":70,"traversals":8,"rounds":args.rounds,"expected":expected.strip(),
                "compiler":subprocess.check_output([cxx,"--version"],text=True).splitlines()[0],
                "rust_status":"measured" if rust else "rustc unavailable (not measured)",
                "metrics":{n:{"median_ms":statistics.median([x["ms"] for x in s]),
                              "median_peak_rss_bytes":statistics.median([x["peak_rss_bytes"] for x in s]),
                              "samples":s} for n,s in results.items()}}
        args.output.write_text(json.dumps(report,indent=2)+"\n")
        print(json.dumps({n:{k:v for k,v in r.items() if k!="samples"} for n,r in report["metrics"].items()},indent=2))
if __name__=="__main__":main()
