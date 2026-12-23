#include "packed_kernels.hpp"
#include <iostream>
#include <limits>
#include <random>

namespace {
unsigned checks=0;
void check(bool c,const char* why) {
    if(!c)throw std::runtime_error(why);
    ++checks;
}
template<typename F> void rejects(F fn,const char* why) {
    try{fn();}catch(const vd::Error&){++checks;return;}
    throw std::runtime_error(why);
}
using vd::I;
void exercise(const std::vector<I>& xs,unsigned width,I sum,I squares) {
    const auto p=vd::pack(xs);
    check(p.width==width,"width mismatch");
    check(vd::packedSum(p)==sum,"sum mismatch");
    check(vd::packedSumSquares(p)==squares,"square sum mismatch");
    const auto material=vd::deserialize(vd::serialize(p));
    check(vd::packedSum(material)==sum&&vd::packedSumSquares(material)==squares,"wire round trip");
}
}

int main() {
    try {
        exercise({},1,0,0);
        exercise({-128,127,-1,0,1},1,-1,32515);
        exercise({-32768,32767,1},2,0,2147418114);
        exercise({-65536,65536,1},4,1,8589934593LL);
        exercise({2147483648LL},8,2147483648LL,4611686018427387904LL);
        exercise({-2147483649LL},8,-2147483649LL,4611686022722355201LL);
        exercise({3037000499LL},8,3037000499LL,9223372030926249001LL);
        exercise(std::vector<I>(vd::MaxCount,-32768),2,-32768000000LL,1073741824000000LL);
        constexpr I hi=std::numeric_limits<I>::max(),lo=std::numeric_limits<I>::min();
        check(vd::packedSum(vd::pack({hi,-hi,1}))==1,"maximum with cancellation");
        check(vd::packedSum(vd::pack({lo,hi}))==-1,"minimum + maximum");
        check(vd::packedSum(vd::pack({lo}))==lo,"minimum");
        rejects([&]{vd::packedSum(vd::pack({hi,1,-1}));},"positive partial overflow");
        rejects([&]{vd::packedSum(vd::pack({lo,-1,1}));},"negative partial overflow");
        rejects([&]{vd::packedSumSquares(vd::pack({lo}));},"minimum square overflow");
        rejects([&]{vd::packedSumSquares(vd::pack({3037000500LL}));},"square overflow");
        rejects([&]{vd::packedSumSquares(vd::pack({3037000499LL,3037000499LL}));},"wide square sum overflow");
        rejects([&]{vd::packedSumSquares(vd::pack({-2147483648LL,-2147483648LL}));},"int32 square sum overflow");
        auto bad=vd::pack({1,2,3});bad.count=4;
        rejects([&]{vd::packedSum(bad);},"packed count");
        bad=vd::pack({1,2,3});bad.width=3;
        rejects([&]{vd::packedSumSquares(bad);},"packed width");
        bad=vd::pack({1,2,3});bad.payload.offset=std::numeric_limits<std::size_t>::max();
        rejects([&]{vd::packedSum(bad);},"packed invalid offset");
        bad=vd::pack({1,2,3});bad.payload.owner.reset();
        rejects([&]{vd::packedSumSquares(bad);},"packed null owner");

        // Deterministic randomized differential agreement at SIMD tail sizes.
        std::mt19937_64 rng(87203);
        for(unsigned n:{1u,7u,15u,31u,37u,64u,99u,2003u}) {
            for(I max:{127,32767,1'000'000}) {
                std::vector<I> xs;I sum=0,sq=0;
                for(unsigned k=0;k<n;++k) {
                    const I x=static_cast<I>(rng()%static_cast<std::uint64_t>(max*2+1))-max;
                    xs.push_back(x);sum+=x;sq+=x*x;
                }
                const auto p=vd::pack(xs);
                const auto restored=vd::deserialize(vd::serialize(p));
                check(vd::packedSum(restored)==sum,"random sum");
                check(vd::packedSumSquares(restored)==sq,"random square sum");
            }
        }
        std::cout<<"packed kernel checks passed: "<<checks<<"\n";
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<"packed kernel test failed: "<<e.what()<<"\n";
        return 1;
    }
}
