"""Generated AOT Int reductions: checked prefix arithmetic, proof and fallback."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from vanta.aot import emit_cpp

CXX = shutil.which("g++") or shutil.which("c++")
ROOT = Path(__file__).resolve().parents[1]
SOURCE = """
fn forward(xs:List[Int], initial:Int)->Int {
    var total=initial; for x in xs { total=total+x; } return total;
}
fn reverse(xs:List[Int], initial:Int)->Int {
    var total=initial; for x in xs { total=x+total; } return total;
}
fn main(){}
"""

HARNESS = r'''
#undef main
#include <random>
using I=va::I;
constexpr I hi=std::numeric_limits<I>::max(), lo=std::numeric_limits<I>::min();
void require(bool ok,const char* msg){if(!ok)throw std::runtime_error(msg);}
using Sum=I(*)(const va::L&,I);
void differential(const std::vector<I>& xs,I initial){
    // Independent mathematical-prefix oracle (no reassociation).
    __int128 p=initial;bool bad=false;
    for(I x:xs){p+=x;if(p<lo||p>hi){bad=true;break;}}
    const va::L list(xs);
    for(Sum run:{vf_forward,vf_reverse}){
        va::fuel=1'000'000;va::depth=0;
        bool overflow=false;I result=0;
        try { result=run(list,initial); }
        catch(const va::Error& e){
            require(std::string(e.what())=="integer overflow","unexpected error");
            overflow=true;
        }
        require(overflow==bad,"prefix overflow mismatch");
        if(!bad){
            require(result==static_cast<I>(p),"mathematical sum mismatch");
            require(va::fuel==1'000'000-xs.size()*2-4,"fuel mismatch");
        }
        require(va::depth==0,"frame leak");
    }
}
std::string error_for(Sum fn,const va::L& xs,I initial,std::uint64_t budget){
    va::fuel=budget;
    try{(void)fn(xs,initial);return "";}catch(const va::Error& e){return e.what();}
}
int main(){
    for(std::size_t n:{0,1,255,256,257,999,1024}){
        for(I initial:{I(0),I(-100),I(100),lo,hi}){
            differential(std::vector<I>(n,0),initial);
            differential(std::vector<I>(n,1),initial);
            differential(std::vector<I>(n,-1),initial);
        }
    }
    std::vector<I> xs(512);
    xs[113]=hi;xs[114]=1;xs[115]=-1;
    differential(xs,0); // final total representable but first prefix overflows.
    xs[113]=lo;xs[114]=-1;xs[115]=1;
    differential(xs,0); // negative underflow.
    xs[113]=lo;xs[114]=hi;xs[115]=1;
    differential(xs,0); // proof rejects; ordered checked fallback succeeds.
    xs[113]=hi;xs[114]=-hi;xs[115]=0;
    differential(xs,-20);
    std::mt19937_64 rng(981);
    std::uniform_int_distribution<I> narrow(-100000,100000),wide(lo,hi);
    xs.assign(12500,0);
    xs[4095]=hi;xs[4096]=1;xs[4097]=-1;
    differential(xs,0); // trap at next block's first addition
    xs.assign(12500,0);
    xs[4095]=lo;xs[4096]=-1;xs[4097]=1;
    differential(xs,0);
    xs[4096]=hi;xs[4097]=1;
    differential(xs,0); // exact fallback succeeds across block boundary
    xs.assign(12500,2);
    differential(xs,-100000); // successful multi-block proof
    xs.assign(12500,0);
    for(std::size_t offset=100;offset+1<xs.size();offset+=4096){
        xs[offset]=hi;xs[offset+1]=-hi;
    }
    differential(xs,0); // repeated coarse failures; fine proofs succeed
    // Trapping prefixes exactly on fine proof/replay boundaries, including
    // the promotion boundary after sixteen successful 256-element chunks.
    for(std::size_t boundary:{255,256,511,512,4095,4096,4351,4352,8191,8192}){
        xs.assign(12500,0);
        xs[100]=hi;xs[101]=-hi;
        xs[boundary]=hi;xs[boundary+1]=1;xs[boundary+2]=-1;
        differential(xs,0);
        xs[boundary]=lo;xs[boundary+1]=-1;xs[boundary+2]=1;
        differential(xs,0);
    }
    // Every fine chunk fails: the adaptive algorithm must fall back to
    // ordered scalar additions, still trapping even after abandonment.
    xs.resize(12500);
    for(std::size_t offset=0;offset<xs.size();offset+=2){
        xs[offset]=hi;xs[offset+1]=-hi;
    }
    differential(xs,0);
    xs[8192]=hi;xs[8193]=1;xs[8194]=-1;
    differential(xs,0);
    // Headroom can change dramatically within a wide pair or across
    // a chunk boundary; every proof starts at the exact previous prefix.
    xs.assign(12500,0);
    xs[255]=hi;xs[256]=-hi;
    xs[511]=lo;xs[512]=hi;xs[513]=1;
    xs[4351]=hi;xs[4352]=-hi;
    differential(xs,0);
    for(unsigned i=0;i<200;++i){
        xs.resize(250+i);
        for(auto& x:xs)x=narrow(rng);
        differential(xs,narrow(rng));
        for(auto& x:xs)x=wide(rng);
        differential(xs,narrow(rng));
    }
    va::L ones(std::vector<I>(300,1));
    require(error_for(vf_forward,ones,hi,5)=="execution budget exceeded",
            "legacy forward precharge behavior changed");
    require(error_for(vf_reverse,ones,hi,5)=="integer overflow",
            "reversed loop must report earlier overflow");
    require(error_for(vf_reverse,ones,hi,4)=="execution budget exceeded",
            "reversed loop must report earlier fuel exhaustion");
    require(error_for(vf_reverse,ones,0,603)=="execution budget exceeded",
            "reversed loop must charge return statement");
    va::fuel=604;
    require(vf_reverse(ones,0)==300&&va::fuel==0,"exact reversed fuel budget");
    return 0;
}
'''


class NativeCoreAOTSum(unittest.TestCase):
    def test_strict_pattern_detection(self):
        cpp = emit_cpp(SOURCE)
        self.assertIn("va::reduceSum(", cpp)
        self.assertIn("va::reduceSumReversed(", cpp)
        other = emit_cpp("""
        fn identity(x:Int)->Int {return x;}
        fn main() {
          var total=0;for x in [1,2,3] { total=identity(x)+total; }
          print(total);
        }
        """)
        self.assertNotIn("va::reduceSum(", other)
        self.assertNotIn("va::reduceSumReversed(", other)

    @unittest.skipUnless(CXX, "C++ compiler unavailable")
    def test_generated_native_prefix_oracle_and_budget(self):
        with tempfile.TemporaryDirectory() as d:
            source = Path(d) / "sum.cpp"
            executable = Path(d) / "sum"
            source.write_text("#define main generated_main\n" + emit_cpp(SOURCE) + HARNESS)
            subprocess.run([CXX, "-std=c++17", "-O2", "-pthread",
                            "-I", str(ROOT / "runtime"), str(source), "-o",
                            str(executable), "-lz"], check=True, timeout=120)
            subprocess.run([str(executable)], check=True, timeout=30)
