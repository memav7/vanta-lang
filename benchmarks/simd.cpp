// Vanta 0.7 explicit SIMD vs portable/autovectorized V0.6 packed loops and
// C++ resident native arrays. All paths consume the same signed integers.
// Build portable binary: g++ -O3 -DNDEBUG -std=c++17 benchmarks/simd.cpp -lz -o build/simd
// Build tuned control:   g++ -O3 -DNDEBUG -march=native -std=c++17 benchmarks/simd.cpp -lz -o build/simd-tuned
// Target attributes dispatch SIMD even when the binary uses portable flags.
#include "../runtime/simd.hpp"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <random>
#include <functional>
#include <string>
#include <sys/resource.h>
using Clock=std::chrono::steady_clock;
using vd::I;
constexpr std::size_t n=1'000'000;
volatile I sink=0;

vd::Packed input(unsigned width,std::uint32_t state){
    std::vector<vd::Octet> w;w.reserve(vd::Header+n*width);
    for(char c:std::string("VPK1"))w.push_back(static_cast<vd::Octet>(c));
    w.push_back(static_cast<vd::Octet>(width));w.push_back(0);vd::addle(w,0,2);vd::addle(w,n,4);vd::addle(w,0,4);
    for(std::size_t i=0;i<n;++i){
        state=state*1664525u+1013904223u;
        I x=width==1?static_cast<I>(state>>24)-128:static_cast<I>(state>>16)-32768;
        // Include the extreme negative pair for correctness in PMADDWD paths.
        if(i<2)x=width==1?-128:-32768;
        vd::addle(w,static_cast<std::uint64_t>(x),width);
    }
    const auto crc=vd::crc(vd::crc(0,w.data(),12),w.data()+vd::Header,w.size()-vd::Header);
    for(unsigned j=0;j<4;++j)w[12+j]=static_cast<vd::Octet>(crc>>(8*j));
    return vd::deserialize(vd::Bytes(std::move(w)));
}
template<class T,unsigned W> std::vector<T> typed(const vd::Packed& p){
    std::vector<T> out(p.count);
    for(std::size_t i=0;i<p.count;++i)out[i]=static_cast<T>(vd::packed_detail::read<W>(p.payload.data()+i*W));
    return out;
}
template<class T> I resident_dot(const std::vector<T>& x,const std::vector<T>& y) {
    // Safety proof: fixture is narrowed to int8/int16; even a million
    // max-absolute products fit int64. Same proof as packed SIMD path.
    I total=0;for(std::size_t i=0;i<x.size();++i)total+=static_cast<I>(x[i])*static_cast<I>(y[i]);return total;
}
template<class T> I resident_sum(const std::vector<T>& x){
    I total=0;for(T v:x)total+=static_cast<I>(v);return total;
}
#if defined(__GNUC__) && !defined(__clang__)
#define SCALAR __attribute__((noinline,optimize("no-tree-vectorize")))
#elif defined(__clang__)
#define SCALAR __attribute__((noinline))
#else
#define SCALAR
#endif
template<unsigned W> SCALAR I strictly_scalar(const vd::Octet* a,const vd::Octet* b,std::size_t count){
    I total=0;
#if defined(__clang__)
#pragma clang loop vectorize(disable) interleave(disable)
#endif
    for(std::size_t i=0;i<count;++i)total+=vd::packed_detail::read<W>(a+i*W)*vd::packed_detail::read<W>(b+i*W);
    return total;
}
#undef SCALAR

vd::Packed materialized_add(const vd::Packed& a,const vd::Packed& b){
    auto x=vd::unpack(a),y=vd::unpack(b);
    for(std::size_t i=0;i<x.size();++i)x[i]+=y[i]; // fixture narrow width proves no overflow
    return vd::pack(x);
}
I frame_checksum(const vd::Packed& result){return static_cast<I>(vd::getle(result.frame,12,4));}

struct Case {
    std::string name;
    std::function<I()> fn;
    I expected;
    std::vector<double> ms;
};
void measure(std::vector<Case>& cases){
    std::vector<std::size_t> order;
    for(std::size_t i=0;i<cases.size();++i){
        order.push_back(i);vd::need(cases[i].fn()==cases[i].expected,"warmup mismatch");
        cases[i].ms.reserve(31);
    }
    std::mt19937 rng(7513);
    for(unsigned trial=0;trial<31;++trial){
        std::shuffle(order.begin(),order.end(),rng);
        for(const auto i:order){
            auto& c=cases[i];
#if defined(__GNUC__) || defined(__clang__)
            asm volatile("" ::: "memory");
#endif
            const auto start=Clock::now();sink=c.fn();const auto end=Clock::now();
            vd::need(sink==c.expected,"benchmark mismatch");
            c.ms.push_back(std::chrono::duration<double,std::milli>(end-start).count());
        }
    }
    for(auto& c:cases){
        std::sort(c.ms.begin(),c.ms.end());
        std::cout<<c.name<<" median_ms="<<std::fixed<<std::setprecision(6)<<c.ms[c.ms.size()/2]
                 <<" checksum="<<c.expected<<"\n";
    }
}
template<class T,unsigned W>
void run(){
    const auto a=input(W,91234),b=input(W,27523);
    const auto x=typed<T,W>(a),y=typed<T,W>(b);
    const auto x64=vd::unpack(a),y64=vd::unpack(b);
    const auto dot=resident_dot(x,y),sq=resident_dot(x,x),sum=resident_sum(x);
    std::cout<<"n="<<n<<" width="<<W<<" backend="<<vd::simdBackend()
             <<" packed_dot_input_bytes="<<a.frame.size+b.frame.size
             <<" resident_int64_dot_input_bytes="<<(x64.capacity()+y64.capacity())*sizeof(I)
             <<" auxiliary_SIMD_payload_bytes=0"<<'\n';
    const auto ref=materialized_add(a,b), direct=vd::packedVectorAdd(a,b);
    vd::need(*ref.frame.owner==*direct.frame.owner,"elementwise add frame mismatch");
    const auto checksum=frame_checksum(ref);
    std::cout<<"add_result_width="<<ref.width<<" add_result_wire_bytes="<<ref.frame.size<<"\n";
    std::vector<Case> cases{
      {"strict scalar packed dot",[&]{return strictly_scalar<W>(a.payload.data(),b.payload.data(),n);},dot,{}},
      {"portable packed dot (compiler auto-vectorization allowed)",[&]{return vd::packedDotScalar(a,b);},dot,{}},
      {"Vanta 0.7 explicit SIMD packed dot",[&]{return vd::packedDot(a,b);},dot,{}},
      {"C++ resident typed dot",[&]{return resident_dot(x,y);},dot,{}},
      {"C++ unpack+int64 dot",[&]{return resident_dot(vd::unpack(a),vd::unpack(b));},dot,{}},
      {"C++ resident int64 dot",[&]{return resident_dot(x64,y64);},dot,{}},
      {"Vanta 0.6 portable packed squares",[&]{return vd::packedSumSquares(a);},sq,{}},
      {"Vanta 0.7 explicit SIMD packed squares",[&]{return vd::packedVectorSumSquares(a);},sq,{}},
      {"Vanta 0.6 portable packed sum",[&]{return vd::packedSum(a);},sum,{}},
      {"Vanta 0.7 explicit SIMD packed sum",[&]{return vd::packedVectorSum(a);},sum,{}},
      {"unpack+int64 add+pack (includes allocation, frame CRC)",[&]{return frame_checksum(materialized_add(a,b));},checksum,{}},
      {"Vanta 0.7 direct adaptive packed add (includes allocation, frame CRC)",[&]{return frame_checksum(vd::packedVectorAdd(a,b));},checksum,{}}
    };
    measure(cases);
}
int main(int argc,char**argv){
    try{
        if(argc==2){
            // Separate subprocesses, starting with the same validated
            // two-int16-column inputs; includes creation in peak RSS.
            const auto a=input(2,91234),b=input(2,27523);
            const std::string mode=argv[1];
            if(mode=="packed")sink=vd::packedDot(a,b);
            else if(mode=="materialized")sink=resident_dot(vd::unpack(a),vd::unpack(b));
            else throw std::runtime_error("expected packed or materialized");
            struct rusage stats{};
            vd::need(getrusage(RUSAGE_SELF,&stats)==0,"RSS query failed");
            std::cout<<"backend="<<vd::simdBackend()<<" mode="<<mode
                     <<" max_rss_raw="<<stats.ru_maxrss<<" checksum="<<sink<<"\n";
            return 0;
        }
        run<std::int8_t,1>();run<std::int16_t,2>();return 0;
    }catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
