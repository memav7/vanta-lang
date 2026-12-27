// Warm matched native embedding benchmark. Verification/IR preparation
// excluded, identical source artifact, scalar args, and checksum required.
#include "register_vm.hpp"
#include <algorithm>
#include <chrono>
#include <fstream>
#include <iostream>
#include <random>
#include <sstream>
int main(int argc,char** argv) {
    using namespace vvm;
    try {
        if(argc!=3)throw Error("usage: bench bytecode entry");
        std::ifstream in(argv[1]);auto p=load(in);
        auto stack=prepare(p);auto reg=register_vm::Prepared::prepare(p,argv[2]);
        HostValue n;n.kind=HostValue::Kind::Int;n.integer=100000;
        std::vector<HostValue> args{n};
        Limits limits;limits.steps=10'000'000;limits.allocation_bytes=256*1024*1024;
        std::ostringstream sink;
        auto call=[&](bool fixed){return fixed?reg.invoke(args,limits):invoke(stack,argv[2],args,sink,limits);};
        const auto expected=call(false);
        if(expected.kind!=HostValue::Kind::Int)throw Error("expected Int result");
        auto timed=[&](bool fixed) {
            auto t=std::chrono::steady_clock::now();auto out=call(fixed);
            auto ns=std::chrono::duration<double,std::milli>(std::chrono::steady_clock::now()-t).count();
            if(out.kind!=expected.kind||out.integer!=expected.integer)throw Error("checksum mismatch");
            return ns;
        };
        for(int i=0;i<3;++i){timed(false);timed(true);}
        std::vector<double> times[2];std::mt19937 rng(42);
        for(int i=0;i<9;++i){
            bool first=(rng()%2)!=0;
            times[first].push_back(timed(first));times[!first].push_back(timed(!first));
        }
        std::cout<<"{\"input\":"<<n.integer<<",\"fuel\":"<<limits.steps<<",\"checksum\":"<<expected.integer;
        for(int i=0;i<2;++i) {
            const char* label=i?"register":"stack";
            std::cout<<",\""<<label<<"_samples_ms\":[";
            for(std::size_t j=0;j<times[i].size();++j)std::cout<<(j?",":"")<<times[i][j];
            std::sort(times[i].begin(),times[i].end());
            std::cout<<"],\""<<label<<"_median_ms\":"<<times[i][times[i].size()/2];
        }
        std::cout<<",\"register_speedup\":"<<times[0][times[0].size()/2]/times[1][times[1].size()/2]<<"}\n";
    } catch(const std::exception& e){std::cerr<<e.what()<<"\n";return 1;}
}
