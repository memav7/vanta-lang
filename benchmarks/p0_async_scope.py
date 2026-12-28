"""Compare immediate join and scoped overlap, same worker work and checksum."""
import json, platform, random, statistics, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from vanta.embed import Program, Limits
SRC="""
fn heavy(n:Int)->Int {
    var i=0;var s=0;
    while i<n {s=(s+i)%1000003;i=i+1;}
    return s;
}
fn immediate(n:Int)->Int {
    let xs=await async heavy([n,n,n,n]);
    let parent=heavy(n);
    return xs[0]+xs[1]+xs[2]+xs[3]+parent;
}
fn overlap(n:Int)->Int {
    var parent=0;
    async xs=heavy([n,n,n,n]) {parent=heavy(n);}
    return xs[0]+xs[1]+xs[2]+xs[3]+parent;
}
fn main(){}
"""
def main():
    n=20000
    expected=5*(n*(n-1)//2%1000003)
    limits=Limits(steps=10_000_000)
    values={"immediate":[],"overlap":[]}
    with Program.compile(SRC) as program:
        for f in values:
            assert program.invoke(f,n,limits=limits).value==expected
        randomizer=random.Random(2026)
        for _ in range(9):
            order=list(values);randomizer.shuffle(order)
            for name in order:
                start=time.perf_counter_ns()
                assert program.invoke(name,n,limits=limits).value==expected
                values[name].append((time.perf_counter_ns()-start)/1e6)
    print(json.dumps({"platform":platform.platform(),"input":n,"checksum":expected,"workers":4,
        "samples_ms":values,"median_ms":{k:statistics.median(v) for k,v in values.items()},
        "note":"Both modes run the same four worker jobs and one parent loop under identical guest step limit; warm Python embedding calls, startup excluded, shared host during regression tests. Scope allows overlap but does not guarantee wall-clock speedup."},indent=2))
if __name__=="__main__":main()
