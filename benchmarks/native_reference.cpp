// Identical deterministic workloads for the native C++ comparison.
// Rust reference implements the same algorithms and outputs.
#include <algorithm>
#include <cstdint>
#include <iostream>
#include <string>
#include <vector>
#include <thread>
#include <numeric>
#include <stdexcept>

std::vector<std::int64_t> values(std::size_t n, std::uint32_t state) {
    std::vector<std::int64_t> xs;
    xs.reserve(n);
    for(std::size_t i=0;i<n;++i){
        state=state*1664525u+1013904223u;
        xs.push_back(static_cast<std::int64_t>(state%2000001u)-1000000);
    }
    return xs;
}
int main(int argc,char** argv){
    if(argc!=4)return 2;
    std::string mode(argv[1]);
    auto n=static_cast<std::size_t>(std::stoull(argv[2]));
    auto seed=static_cast<std::uint32_t>(std::stoul(argv[3]));
    if(mode=="integer"){
        std::int64_t sum=0;
        std::uint32_t state=seed;
        for(std::size_t i=0;i<n;++i){
            state=state*1664525u+1013904223u;
            sum+=state%1000000u;
        }
        std::cout<<sum<<"\n";
    }else if(mode=="sort"){
        auto xs=values(n,seed);
        if(xs.size()<5)return 2;
        std::sort(xs.begin(),xs.end());
        auto middle=xs[n/2];
        std::cout<<xs.front()<<"\n"<<middle<<"\n"<<xs.back()<<"\n";
        std::cout<<(std::lower_bound(xs.begin(),xs.end(),middle)-xs.begin())<<"\n[";
        for(std::size_t i=0;i<5;++i){if(i)std::cout<<", ";std::cout<<xs[n-1-i];}
        std::cout<<"]\n";
    }else if(mode=="parallel"){
        auto xs=values(n,seed);
        std::vector<std::int64_t> out(n);
        const std::size_t workers=4;
        std::vector<std::thread> threads;
        for(std::size_t w=1;w<workers;++w){
            std::size_t a=n*w/workers,b=n*(w+1)/workers;
            threads.emplace_back([&,a,b](){for(auto i=a;i<b;++i)out[i]=xs[i]*xs[i];});
        }
        for(std::size_t i=0;i<n/workers;++i)out[i]=xs[i]*xs[i];
        for(auto& t:threads)t.join();
        std::cout<<std::accumulate(out.begin(),out.end(),std::int64_t{0})<<"\n"<<out.front()<<"\n"<<out.back()<<"\n";
    }else return 2;
}
