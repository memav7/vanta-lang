#include "work_pool.hpp"
#include <iostream>
#include <cassert>
#include <atomic>
int main(){
    for(std::size_t workers: {1u,2u,4u,8u}){
        vd::WorkPool pool(workers);
        for(int round=0;round<20;++round){
            std::vector<int> output(256);
            pool.run(output.size(),[&](std::size_t i){output[i]=int(i)+round;});
            for(std::size_t i=0;i<output.size();++i)assert(output[i]==int(i)+round);
        }
        bool rejected=false;
        try{pool.run(64,[](std::size_t i){if(i==7)throw std::runtime_error("test");});}catch(const std::runtime_error&){rejected=true;}
        assert(rejected);
        std::atomic<unsigned> count{0};
        pool.run(100,[&](std::size_t){++count;});assert(count==100);
        try{pool.run(vd::WorkPool::max_blocks+1,[](auto){});assert(false);}catch(const vd::Error&){}
    }
    // Multiple independent callers serialize jobs; no shared result corruption.
    vd::WorkPool pool(4);
    std::atomic<unsigned> count{0};std::vector<std::thread> callers;
    for(int i=0;i<4;++i)callers.emplace_back([&]{for(int j=0;j<20;++j)pool.run(50,[&](auto){++count;});});
    for(auto& t:callers)t.join();
    assert(count==4000);
    std::cout<<"bounded reusable worker pool checks passed\n";
}
