#include "async_pool.hpp"
#include <atomic>
#include <cassert>
#include <chrono>
#include <stdexcept>
#include <thread>
#include <vector>
#include <iostream>

using namespace std::chrono_literals;
void await_count(const std::atomic<int>& count,int target) {
    auto deadline=std::chrono::steady_clock::now()+5s;
    while(count.load()<target && std::chrono::steady_clock::now()<deadline)
        std::this_thread::sleep_for(1ms);
    assert(count.load()>=target);
}
int main(){
    vd::AsyncPool pool(4);
    std::atomic<int> started{0},completed{0};
    std::atomic<bool> release{false};
    auto blocked=[&](std::size_t,const std::atomic<bool>& cancelled){
        ++started;
        while(!release.load() && !cancelled.load())std::this_thread::sleep_for(1ms);
        ++completed;
    };
    auto a=pool.submit(32,blocked);
    await_count(started,4);
    auto b=pool.submit(32,blocked);
    auto c=pool.submit(32,blocked);
    auto d=pool.submit(32,blocked);
    bool rejected=false;
    try {auto over=pool.submit(1,blocked);}catch(const std::runtime_error&){rejected=true;}
    assert(rejected && started.load()==4);
    // d is wholly queued; cancellation must not wait for unrelated active work.
    d.cancel();
    assert(started.load()==4);
    auto e=pool.submit(32,blocked);
    release=true;
    assert(a.join() && b.join() && c.join() && e.join());
    assert(started==128 && completed==128);

    auto fault=pool.submit(32,[](std::size_t i,const std::atomic<bool>& cancelled){
        if(i==0)throw std::runtime_error("worker fault");
        while(!cancelled.load())std::this_thread::sleep_for(1ms);
    });
    assert(!fault.join());

    std::atomic<int> entered{0},exited{0};
    {
        auto dropped=pool.submit(4,[&](std::size_t,const std::atomic<bool>& cancelled){
            ++entered;
            while(!cancelled.load())std::this_thread::sleep_for(1ms);
            ++exited;
        });
        await_count(entered,4);
    }
    assert(exited.load()==4); // scope destruction joins active callbacks

    release=false;started=0;completed=0;
    auto active=pool.submit(4,blocked);
    await_count(started,4);
    auto queued=pool.submit(4,blocked);
    bool expired=false;
    try{queued.join([]{throw std::runtime_error("host cancelled");});}
    catch(const std::runtime_error&){expired=true;}
    assert(expired && started.load()==4);
    release=true;assert(active.join());

    std::atomic<int> count{0};
    std::vector<std::thread> callers;
    for(int i=0;i<8;++i)callers.emplace_back([&]{
        for(int j=0;j<100;++j){
            auto batch=pool.submit(4,[&](std::size_t,const std::atomic<bool>&){++count;});
            assert(batch.join());
        }
    });
    for(auto& caller:callers)caller.join();
    assert(count==3200);
    std::cout<<"bounded async scheduler admission/cancellation/stress checks passed\n";
}
