#include "../runtime/parallel_packed.hpp"
#include <chrono>
#include <iostream>
#include <random>
#include <algorithm>
#include <iomanip>
volatile vd::I sink=0;
int main(){
    constexpr int rounds=21;
    constexpr std::size_t n=1000000;
    std::mt19937 rng(717);std::vector<vd::I>a(n),b(n);
    for(std::size_t i=0;i<n;++i){a[i]=static_cast<int>(rng()%65536)-32768;b[i]=static_cast<int>(rng()%65536)-32768;}
    auto x=vd::pack(a),y=vd::pack(b);auto expected=vd::packedDotScalar(x,y);
    vd::WorkPool pool(4);
    std::vector<double> seq,par;
    for(int i=-3;i<rounds;++i){
        for(int r=0;r<2;++r){
            bool parallel=(r+(i+3))%2!=0;
            auto start=std::chrono::steady_clock::now();
            asm volatile("" ::: "memory");
            sink=parallel?vd::packedParallelDot(x,y,pool):vd::packedDot(x,y);
            double ms=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-start).count();
            if(sink!=expected)return 3;
            if(i>=0)(parallel?par:seq).push_back(ms);
        }
    }
    std::sort(seq.begin(),seq.end());std::sort(par.begin(),par.end());
    std::cout<<"backend="<<vd::simdBackend()<<" values="<<n<<" repetitions="<<rounds<<" checksum="<<expected
      <<" serial_simd_median_ms="<<std::setprecision(8)<<seq[rounds/2]<<" reusable_4worker_median_ms="<<par[rounds/2]<<" payload_bytes="<<2*n*2<<"\n";
}
