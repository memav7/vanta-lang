// V0.5 packed scans versus v0.4-style unpack + reduction and an equivalent
// C++ int64 vector reduction. Timings start with the stated input resident.
// Build: c++ -std=c++17 -O3 -march=native -DNDEBUG benchmarks/packed_kernels.cpp -lz -o build/packed-kernels
#include "../runtime/packed_kernels.hpp"
#include <chrono>
#include <iomanip>
#include <iostream>
#include <string>
#include <sys/resource.h>

using vd::I;
using Vec=std::vector<I>;
using Clock=std::chrono::steady_clock;
volatile I sink=0;
constexpr std::size_t n=1'000'000;

// Build a validated int16 wire input directly without a temporary int64
// vector. Thus RSS runs begin with genuinely compact data resident.
vd::Packed input() {
    std::vector<vd::Octet> w;w.reserve(vd::Header+n*2);
    for(auto x:std::string("VPK1"))w.push_back(static_cast<vd::Octet>(x));
    w.push_back(2);w.push_back(0);vd::addle(w,0,2);vd::addle(w,n,4);vd::addle(w,0,4);
    std::uint32_t state=15721;
    for(std::size_t i=0;i<n;++i) {
        state=state*1664525u+1013904223u;
        auto x=static_cast<I>(state%60001)-30000;
        vd::addle(w,static_cast<std::uint64_t>(x),2);
    }
    const auto crc=vd::crc(vd::crc(0,w.data(),12),w.data()+vd::Header,w.size()-vd::Header);
    for(unsigned j=0;j<4;++j)w[12+j]=static_cast<vd::Octet>(crc>>(8*j));
    return vd::deserialize(vd::Bytes(std::move(w)));
}

I vec_sum(const Vec& v) {
    // Match v0.5 semantics. Prove int64 safety from max magnitude before
    // using the speculative unsigned accumulation; fallback is checked.
    if(v.empty())return 0;
    std::uint64_t m=0,u=0;
    for(I x:v) {
        const auto mag=x<0?std::uint64_t(-(x+1))+1:std::uint64_t(x);
        m=std::max(m,mag);u+=static_cast<std::uint64_t>(x);
    }
    if(m<=std::uint64_t(std::numeric_limits<I>::max())/v.size()) {
        return (u>>63)?-1-static_cast<I>(~u):static_cast<I>(u);
    }
    I total=0;for(I x:v)total=vd::packed_detail::checked_add(total,x);return total;
}
I vec_squares(const Vec& v) {
    // Identical one-pass speculative range proof employed by v0.4 AOT
    // sumSquares (apart from the language collection limit/fuel accounting).
    if(v.empty())return 0;
    std::uint64_t m=0,candidate=0;
    for(I x:v) {
        const auto mag=x<0?std::uint64_t(-(x+1))+1:std::uint64_t(x);
        m=std::max(m,mag);
        const auto u=static_cast<std::uint64_t>(x);candidate+=u*u;
    }
    const auto per=std::uint64_t(std::numeric_limits<I>::max())/v.size();
    if(m==0||m<=per/m)return static_cast<I>(candidate);
    I total=0;for(I x:v)total=vd::packed_detail::checked_add(total,vd::packed_detail::checked_square(x));
    return total;
}

template<class F> void bench(const char* name,F f) {
    const auto expected=f();
    std::vector<double> times;
    for(int i=0;i<15;++i) {
        // Read each result through a volatile store. Memory barrier prevents
        // a compiler from reusing a pure reduction across timing windows.
        asm volatile("" ::: "memory");
        const auto start=Clock::now();
        sink=f();
        const auto end=Clock::now();
        vd::need(sink==expected,"benchmark mismatch");
        times.push_back(std::chrono::duration<double,std::milli>(end-start).count());
    }
    std::sort(times.begin(),times.end());
    std::cout<<name<<" median_ms="<<std::fixed<<std::setprecision(6)<<times[times.size()/2]<<" checksum="<<expected<<"\n";
}

int main(int argc,char** argv) {
    try {
        const auto p=input();
        if(argc==2) {
            // Run these as distinct processes for peak RSS. The direct mode
            // never creates a materialized vector before/after measurement.
            std::string mode=argv[1];
            if(mode=="packed")sink=vd::packedSumSquares(p);
            else if(mode=="materialized")sink=vec_squares(vd::unpack(p));
            else throw std::runtime_error("expected packed or materialized");
            struct rusage stats{};
            vd::need(getrusage(RUSAGE_SELF,&stats)==0,"RSS query failed");
            // Linux reports KiB; macOS reports bytes.
            std::cout<<"mode="<<mode<<" max_rss_raw="<<stats.ru_maxrss<<" checksum="<<sink<<"\n";return 0;
        }
        auto xs=vd::unpack(p);
        const I sum=vec_sum(xs),squares=vec_squares(xs);
        vd::need(vd::packedSum(p)==sum&&vd::packedSumSquares(p)==squares,"reference mismatch");
        std::cout<<"n="<<n<<" width="<<p.width<<" packed_wire_bytes="<<p.frame.size
                 <<" materialized_vector_capacity_bytes="<<xs.capacity()*sizeof(I)
                 <<" direct_extra_payload_allocation_bytes=0\n";
        bench("Vanta 0.5 packed sum",[&]{return vd::packedSum(p);});
        bench("Vanta 0.4 unpack + checked C++ vector sum",[&]{return vec_sum(vd::unpack(p));});
        bench("C++ resident int64 vector sum",[&]{return vec_sum(xs);});
        bench("Vanta 0.5 packed sumSquares",[&]{return vd::packedSumSquares(p);});
        bench("Vanta 0.4 unpack + checked C++ vector sumSquares",[&]{return vec_squares(vd::unpack(p));});
        bench("C++ resident int64 vector sumSquares",[&]{return vec_squares(xs);});
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<"\n";return 1;
    }
}
