#pragma once
// Bounded reusable workers for trusted native kernels. Not a general user-code
// scheduler. Each call leases disjoint cache-sized blocks; caller participates.
#include "packed_kernels.hpp"
#include <atomic>
#include <condition_variable>
#include <exception>
#include <functional>
#include <mutex>
#include <thread>
#include <vector>

namespace vd {
class WorkPool {
    std::mutex invocation_, state_;
    std::condition_variable changed_, completed_;
    std::vector<std::thread> threads_;
    std::function<void(std::size_t)> task_;
    std::atomic<std::size_t> next_{0};
    std::atomic<bool> failed_{false};
    std::exception_ptr error_;
    std::size_t count_=0, remaining_=0, generation_=0;
    bool stopping_=false;
    void consume() noexcept {
        try {
            while(!failed_.load(std::memory_order_acquire)){
                auto i=next_.fetch_add(1,std::memory_order_relaxed);
                if(i>=count_)break;
                task_(i);
            }
        } catch(...) {
            std::lock_guard<std::mutex> g(state_);
            if(!error_)error_=std::current_exception();
            failed_.store(true,std::memory_order_release);
        }
    }
    void worker() noexcept {
        std::size_t seen=0;
        for(;;) {
            std::unique_lock<std::mutex> g(state_);
            changed_.wait(g,[&]{return stopping_||generation_!=seen;});
            if(stopping_)return;
            seen=generation_;g.unlock();consume();g.lock();
            if(--remaining_==0)completed_.notify_one();
        }
    }
    void stop() noexcept {
        {std::lock_guard<std::mutex> g(state_);stopping_=true;}
        changed_.notify_all();
        for(auto& t:threads_)if(t.joinable())t.join();
    }
public:
    static constexpr std::size_t max_workers=8, max_blocks=4096;
    explicit WorkPool(std::size_t workers){
        need(workers>=1&&workers<=max_workers,"worker count limit");
        try{threads_.reserve(workers-1);for(std::size_t i=1;i<workers;++i)threads_.emplace_back([this]{worker();});}
        catch(...){stop();throw;}
    }
    WorkPool(const WorkPool&)=delete;WorkPool& operator=(const WorkPool&)=delete;
    ~WorkPool(){stop();}
    std::size_t workers()const noexcept{return threads_.size()+1;}
    // Native host callbacks must be thread-safe, not invoke the same pool,
    // and not destroy a pool while run() is active. Blocks processed once
    // unless a callback throws, in which case all workers join the barrier.
    template<class F> void run(std::size_t blocks,F&& fn){
        need(blocks<=max_blocks,"work block limit");
        if(!blocks)return;
        std::lock_guard<std::mutex> serial(invocation_);
        {
            std::lock_guard<std::mutex> g(state_);
            task_=std::forward<F>(fn);count_=blocks;remaining_=threads_.size();
            error_=nullptr;failed_.store(false,std::memory_order_relaxed);next_.store(0,std::memory_order_relaxed);
            ++generation_;
        }
        changed_.notify_all();consume();
        std::unique_lock<std::mutex> g(state_);
        completed_.wait(g,[&]{return remaining_==0;});
        task_=nullptr;auto error=error_;g.unlock();
        if(error)std::rethrow_exception(error);
    }
};
// Share workers by requested width, at most one shared pool (four or fewer
// hardware threads) for the language primitive. Host can construct its own.
inline WorkPool& defaultWorkPool(){
    static WorkPool pool(std::max<std::size_t>(1,std::min<std::size_t>(4,std::thread::hardware_concurrency())));
    return pool;
}
}
