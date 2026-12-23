#include "simd.hpp"
#include <iostream>
#include <random>
#include <limits>
#include <cstring>

namespace {
unsigned tests=0;
void check(bool yes,const char* msg) {
    if(!yes)throw std::runtime_error(msg);
    ++tests;
}
template<class F> void rejects(F fn,const char* msg) {
    try{fn();}catch(const vd::Error&){++tests;return;}throw std::runtime_error(msg);
}
using vd::I;
constexpr I hi=std::numeric_limits<I>::max(),lo=std::numeric_limits<I>::min();

vd::Packed shifted(vd::Packed p) {
    // Copy validated bytes into a deliberately unaligned payload view:
    // SIMD must accept arbitrary byte alignment (including odd offsets).
    std::vector<vd::Octet> bytes{0xaa};
    if(p.payload.size)bytes.insert(bytes.end(),p.payload.data(),p.payload.data()+p.payload.size);
    bytes.push_back(0xbb);p.payload=vd::Bytes(std::move(bytes)).slice(1,p.payload.size);
    p.frame=vd::Bytes();return p;
}
void check_sum(const vd::Packed& p,I expected) {
    check(vd::packedVectorSum(p)==expected,"dispatch sum");
    check(vd::packedSum(p)==expected,"fallback sum");
#if defined(VANTA_X86_SIMD)
    const auto n=p.count;const auto d=p.payload.data();
    if(__builtin_cpu_supports("avx2")){
        switch(p.width){
            case 1:check(vd::simd_detail::sum2<1>(d,n)==expected,"avx2 int8 sum");break;
            case 2:check(vd::simd_detail::sum2<2>(d,n)==expected,"avx2 int16 sum");break;
            case 4:check(vd::simd_detail::sum2<4>(d,n)==expected,"avx2 int32 sum");break;
        }
    }
    if(__builtin_cpu_supports("avx512f")&&__builtin_cpu_supports("avx512bw")&&
       __builtin_cpu_supports("avx512dq")&&__builtin_cpu_supports("avx2")){
        switch(p.width){
            case 1:check(vd::simd_detail::sum512<1>(d,n)==expected,"avx512 int8 sum");break;
            case 2:check(vd::simd_detail::sum512<2>(d,n)==expected,"avx512 int16 sum");break;
            case 4:check(vd::simd_detail::sum512<4>(d,n)==expected,"avx512 int32 sum");break;
        }
    }
#endif
}
void check_dot(const vd::Packed& a,const vd::Packed& b,I expected) {
    check(vd::packedDot(a,b)==expected,"dispatch dot");
    check(vd::packedDotScalar(a,b)==expected,"fallback dot");
#if defined(VANTA_X86_SIMD)
    if(a.width==b.width&&a.width<=2){
        const auto x=a.payload.data(),y=b.payload.data();const auto n=a.count;
        if(__builtin_cpu_supports("avx2"))
            check((a.width==1?vd::simd_detail::dot2<1>(x,y,n):vd::simd_detail::dot2<2>(x,y,n))==expected,"avx2 dot");
        if(__builtin_cpu_supports("avx512f")&&__builtin_cpu_supports("avx512bw")&&
           __builtin_cpu_supports("avx512dq")&&__builtin_cpu_supports("avx2"))
            check((a.width==1?vd::simd_detail::dot512<1>(x,y,n):vd::simd_detail::dot512<2>(x,y,n))==expected,"avx512 dot");
    }
#endif
}
void differential(const std::vector<I>& a,const std::vector<I>& b) {
    check(a.size()==b.size(),"test length");
    I sum=0,sq=0,dot=0;
    for(std::size_t i=0;i<a.size();++i){
        sum=vd::packed_detail::checked_add(sum,a[i]);
        sq=vd::packed_detail::checked_add(sq,vd::packed_detail::checked_square(a[i]));
        dot=vd::packed_detail::checked_add(dot,vd::simd_detail::checked_mul(a[i],b[i]));
    }
    const auto pa=vd::pack(a),pb=vd::pack(b);
    check_sum(pa,sum);check_dot(pa,pb,dot);
    check(vd::packedVectorSumSquares(pa)==sq,"square reduction");
    check_dot(pa,pa,sq);
    std::vector<I> sumvec;sumvec.reserve(a.size());
    for(std::size_t i=0;i<a.size();++i)sumvec.push_back(vd::packed_detail::checked_add(a[i],b[i]));
    const auto added=vd::packedVectorAdd(pa,pb);
    const auto ref=vd::pack(sumvec);
    check(added.width==ref.width&&added.count==ref.count,"adaptive add shape");
    check(vd::unpack(added)==sumvec,"elementwise add values");
    check(*added.frame.owner==*ref.frame.owner,"canonical add frame");
    check(vd::unpack(vd::deserialize(added.frame))==sumvec,"add frame valid");
    const auto pa1=shifted(pa),pb1=shifted(pb);
    check_sum(pa1,sum);check_dot(pa1,pb1,dot);
    check(vd::unpack(vd::packedVectorAdd(pa1,pb1))==sumvec,"unaligned add");
}
}

int main(){
    try{
        differential({},{});
        differential({-128,127},{127,-128});
        differential({-32768,32767},{-32768,32767});
        differential({2147483648LL},{-1});
        differential({-2147483648LL},{-32768});
        // Every vector lane has exactly the exceptional PMADDWD signed pair:
        // -32768 * -32768 + -32768 * -32768 = 2^31 (not signed int32).
        const std::vector<I> mins(vd::MaxCount,-32768);
        const auto p=vd::pack(mins);
        check_sum(p,-32768000000LL);
        check_dot(p,p,1073741824000000LL);
        check(vd::packedVectorSumSquares(p)==1073741824000000LL,"max narrow squares");
        check_sum(vd::pack(std::vector<I>(vd::MaxCount,2147483647LL)),2147483647000000LL);
        check_sum(vd::pack(std::vector<I>(vd::MaxCount,-2147483648LL)),-2147483648000000LL);
        std::vector<I> a(129,-32768),b(129,32767);a[0]=a[1]=b[0]=b[1]=-32768;
        differential(a,b);
        std::mt19937_64 rng(97213);
        for(std::size_t n:{1u,7u,8u,15u,16u,17u,31u,32u,33u,63u,64u,65u,99u,4097u}){
            for(I width:{127LL,32767LL,1000000LL}){
                std::vector<I> x,y;
                for(std::size_t i=0;i<n;++i){
                    x.push_back(static_cast<I>(rng()%(2*width+1))-width);
                    y.push_back(static_cast<I>(rng()%(2*width+1))-width);
                }
                differential(x,y);
            }
        }
        differential({-32768,32767,1},{1,2,-128});
        check_dot(vd::pack({hi,-hi,1}),vd::pack({1,1,1}),1);
        check_dot(vd::pack({lo,hi}),vd::pack({1,1}),-1);
        check_dot(vd::pack({lo}),vd::pack({1}),lo);
        check_dot(vd::pack({3037000499LL}),vd::pack({3037000499LL}),9223372030926249001LL);
        rejects([&]{vd::packedDot(vd::pack({lo}),vd::pack({-1}));},"min times -1 overflow");
        rejects([&]{vd::packedDot(vd::pack({hi}),vd::pack({2}));},"multiplication overflow");
        rejects([&]{vd::packedDot(vd::pack({hi,1,-1}),vd::pack({1,1,1}));},"positive prefix overflow");
        rejects([&]{vd::packedDot(vd::pack({lo,-1,1}),vd::pack({1,1,1}));},"negative prefix overflow");
        rejects([&]{vd::packedVectorSumSquares(vd::pack({3037000500LL}));},"square overflow");
        rejects([&]{vd::packedVectorSumSquares(vd::pack({-2147483648LL,-2147483648LL}));},"square prefix overflow");
        rejects([&]{vd::packedVectorSum(vd::pack({hi,1,-1}));},"sum prefix overflow");
        rejects([&]{vd::packedDot(vd::pack({1}),vd::pack({1,2}));},"mismatched lengths");
        rejects([&]{vd::packedVectorAdd(vd::pack({1}),vd::pack({1,2}));},"add mismatched lengths");
        rejects([&]{vd::packedVectorAdd(vd::pack({hi}),vd::pack({1}));},"add positive overflow");
        rejects([&]{vd::packedVectorAdd(vd::pack({lo}),vd::pack({-1}));},"add negative overflow");
        // Equal width vectors widening by one or collapsing to narrower.
        for(I base:std::array<I,4>{127,32767,2147483647,hi/2}){
            const auto pa=vd::pack(std::vector<I>(65,base));
            const auto pb=vd::pack(std::vector<I>(65,base));
            const auto neg=vd::pack(std::vector<I>(65,-base));
            const auto wide=vd::packedVectorAdd(pa,pb);
            check(vd::unpack(wide)==std::vector<I>(65,base*2),"widened add");
            check(wide.width==vd::width_for(0,base*2),"add widened width");
            const auto narrow=vd::packedVectorAdd(pa,neg);
            check(narrow.width==1&&vd::unpack(narrow)==std::vector<I>(65,0),"add narrowed width");
        }
        const auto good=vd::pack({1,2,3});
        for(int k=0;k<5;++k){
            auto bad=good;
            switch(k){
                case 0:bad.count=vd::MaxCount+1;break;
                case 1:bad.width=3;break;
                case 2:bad.payload.owner.reset();break;
                case 3:bad.payload.offset=std::numeric_limits<std::size_t>::max();break;
                default:bad.payload.size++;break;
            }
            rejects([&]{vd::packedDot(bad,good);},"invalid lhs extent");
            rejects([&]{vd::packedDot(good,bad);},"invalid rhs extent");
            rejects([&]{vd::packedVectorSum(bad);},"invalid sum extent");
            rejects([&]{vd::packedVectorAdd(bad,good);},"invalid add extent");
        }
        std::cout<<"SIMD checks passed: "<<tests<<" backend="<<vd::simdBackend()<<"\n";return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
