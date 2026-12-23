#include "parallel_packed.hpp"
#include <cassert>
#include <iostream>
#include <random>
int main(){
    std::mt19937 rng(12344);
    for(unsigned workers:{1u,2u,4u}){
        vd::WorkPool pool(workers);
        for(std::size_t n:{0u,1u,262144u,262147u,1000000u}){
            std::vector<vd::I> a(n),b(n);
            for(std::size_t i=0;i<n;++i){a[i]=static_cast<int>(rng()%65536)-32768;b[i]=static_cast<int>(rng()%65536)-32768;}
            auto pa=vd::pack(a),pb=vd::pack(b);assert(vd::packedParallelDot(pa,pb,pool)==vd::packedDotScalar(pa,pb));
        }
    }
    auto a=vd::pack({INT64_MAX,2}),b=vd::pack({2,1});bool bad=false;
    try{vd::packedParallelDot(a,b);}catch(const vd::Error&){bad=true;}assert(bad);
    std::cout<<"parallel packed dot tests passed\n";
}
