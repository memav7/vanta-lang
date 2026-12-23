// In-process kernel-only measurement, shared runtime inputs and output checks.
// Both compiled with the same C++ compiler/flags. The "Vanta" algorithm is
// exactly the checked AOT helper va::sumSquares, not a separately faked result.
#include "../runtime/aot.hpp"
#include <iostream>
#include <chrono>
#include <numeric>
#include <array>
#include <algorithm>
#include <iomanip>
#include <random>

using va::I; using L=std::vector<I>;
using clock_type=std::chrono::steady_clock;
__attribute__((noinline)) I vanta(const L& xs){return va::sumSquares(va::L(xs));}
__attribute__((noinline)) I cpp_checked_materialized(const L& xs){
    va::need(xs.size()<=100000,"collection limit"); L squares; squares.reserve(xs.size());
    for(auto x:xs)squares.push_back(va::mul(x,x));
    I out=0;for(auto x:squares)out=va::add(out,x);return out;
}
__attribute__((noinline)) I cpp_checked_fused(const L& xs){
    va::need(xs.size()<=100000,"collection limit"); I out=0;
    for(auto x:xs)out=va::add(out,va::mul(x,x));return out;
}
__attribute__((noinline)) I cpp_range_proven_fused(const L& xs){
    va::need(xs.size()<=100000,"collection limit");
    if(xs.empty())return 0;
    std::uint64_t max_abs=0;
    for(auto x:xs)max_abs=std::max(max_abs,va::magnitude(x));
    const auto per=std::uint64_t(std::numeric_limits<I>::max())/xs.size();
    I out=0;
    if(max_abs==0||max_abs<=per/max_abs){for(auto x:xs)out+=x*x;return out;}
    for(auto x:xs)out=va::add(out,va::mul(x,x));return out;
}
__attribute__((noinline)) I cpp_equivalent_one_pass(const L& xs){
    va::need(xs.size()<=100000,"collection limit");
    if(xs.empty())return 0;
    std::uint64_t max_abs=0,candidate=0;
    for(auto x:xs){
        max_abs=std::max(max_abs,va::magnitude(x));
        const auto u=static_cast<std::uint64_t>(x);
        candidate+=u*u;
    }
    const auto per=std::uint64_t(std::numeric_limits<I>::max())/xs.size();
    if(max_abs==0||max_abs<=per/max_abs)return static_cast<I>(candidate);
    I out=0;for(auto x:xs)out=va::add(out,va::mul(x,x));return out;
}
using Kernel=I(*)(const L&);
struct Result {double millis;std::uint64_t checksum;};
Result measure(Kernel fn, const L& input,std::size_t repeats) {
    L xs=input;
    va::fuel=std::numeric_limits<std::uint64_t>::max();
    const auto start=clock_type::now();
    std::uint64_t checksum=0;
    for(std::size_t i=0;i<repeats;++i) {
        // Mutation of the caller-owned input stops a compiler from hoisting
        // the same computation. The Vanta source kernel itself cannot mutate.
        xs[i%xs.size()]=static_cast<I>(i%1000001);
        checksum^=static_cast<std::uint64_t>(fn(xs));
    }
    auto elapsed=std::chrono::duration<double,std::milli>(clock_type::now()-start).count();
    return {elapsed,checksum};
}
int main(int argc,char** argv) {
    if(argc!=3)return 2;
    const auto n=std::stoul(argv[1]), repeats=std::stoul(argv[2]);
    if(n==0||n>100000||repeats==0||repeats>5000)return 2;
    L xs(n); std::uint32_t state=314159;
    for(auto& x:xs){state=state*1664525u+1013904223u; x=static_cast<I>(state%2000001u)-1000000;}
    std::array<Kernel,5> funcs{vanta,cpp_checked_materialized,cpp_checked_fused,cpp_range_proven_fused,cpp_equivalent_one_pass};
    const std::array<std::string,5> names{"Vanta AOT freeze + fused","C++ checked materialized","C++ checked fused","C++ range-proven two-pass","C++ equivalent one-pass"};
    std::array<std::vector<double>,5> samples;
    auto warm=measure(funcs[0],xs,3).checksum;
    for(std::size_t k=1;k<funcs.size();++k)if(measure(funcs[k],xs,3).checksum!=warm)return 3;
    std::uint64_t expected=0;bool first=true;
    std::array<int,5> order{0,1,2,3,4};std::mt19937 rng(737);
    for(int round=0;round<7;++round){
        std::shuffle(order.begin(),order.end(),rng);
        for(auto k:order){
            auto r=measure(funcs[k],xs,repeats);
            if(first){expected=r.checksum;first=false;}
            if(r.checksum!=expected){std::cerr<<"checksum mismatch\n";return 3;}
            samples[k].push_back(r.millis);
        }
    }
    std::cout<<"elements="<<n<<" repetitions="<<repeats<<" checksum="<<expected<<"\n";
    for(std::size_t k=0;k<funcs.size();++k){
        auto s=samples[k];std::sort(s.begin(),s.end());
        std::cout<<names[k]<<": median_ms="<<std::fixed<<std::setprecision(3)<<s[s.size()/2]<<" samples_ms=";
        for(auto x:s)std::cout<<x<<",";
        std::cout<<"\n";
    }
}
