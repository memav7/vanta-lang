#pragma once
// Bounded reusable workers for trusted native kernels. Not a general user-code
// scheduler. Each call leases disjoint cache-sized blocks; caller participates.
#include "packed_kernels.hpp"
#include <atomic>
#include <condition_variable>
#include <exception>
#include <functional>
#include <memory>
#include <mutex>
#include <thread>
#include <vector>
#if !defined(_WIN32)
#include <unistd.h>
#endif

namespace vd {
// A forked child inherits a pool object but none of its worker threads (and
// possibly mutexes held by them at fork time). Pools therefore remember the
// process that created them and, in any other process, run work serially on
// the calling thread without touching their threads or locks.
inline long current_process_id() noexcept {
#if defined(_WIN32)
    return 0;  // No fork on Windows.
#else
    return static_cast<long>(::getpid());
#endif
}
class WorkPool {
    // All thread and synchronization state lives in one heap block. In a
    // forked child, destroying it is unsafe: joining the parent's threads is
    // undefined, destroying a joinable std::thread terminates, and glibc's
    // pthread_cond_destroy waits for the inherited (now nonexistent) waiters.
    // The child therefore leaks the block deliberately.
    struct Shared {
        std::mutex invocation, state;
        std::condition_variable changed, completed;
        std::vector<std::thread> threads;
        std::function<void(std::size_t)> task;
        std::atomic<std::size_t> next{0};
        std::atomic<bool> failed{false};
        std::exception_ptr error;
        std::size_t count=0, remaining=0, generation=0;
        bool stopping=false;
        void consume() noexcept {
            try {
                while(!failed.load(std::memory_order_acquire)){
                    auto i=next.fetch_add(1,std::memory_order_relaxed);
                    if(i>=count)break;
                    task(i);
                }
            } catch(...) {
                std::lock_guard<std::mutex> g(state);
                if(!error)error=std::current_exception();
                failed.store(true,std::memory_order_release);
            }
        }
        void worker() noexcept {
            std::size_t seen=0;
            for(;;) {
                std::unique_lock<std::mutex> g(state);
                changed.wait(g,[&]{return stopping||generation!=seen;});
                if(stopping)return;
                seen=generation;g.unlock();consume();g.lock();
                if(--remaining==0)completed.notify_one();
            }
        }
        void stop() noexcept {
            {std::lock_guard<std::mutex> g(state);stopping=true;}
            changed.notify_all();
            for(auto& t:threads)if(t.joinable())t.join();
        }
    };
    const long owner_=current_process_id();
    std::unique_ptr<Shared> s_=std::make_unique<Shared>();
    bool forked() const noexcept {return current_process_id()!=owner_;}
public:
    static constexpr std::size_t max_workers=8, max_blocks=4096;
    explicit WorkPool(std::size_t workers){
        need(workers>=1&&workers<=max_workers,"worker count limit");
        Shared* shared=s_.get();
        try{shared->threads.reserve(workers-1);for(std::size_t i=1;i<workers;++i)shared->threads.emplace_back([shared]{shared->worker();});}
        catch(...){shared->stop();throw;}
    }
    WorkPool(const WorkPool&)=delete;WorkPool& operator=(const WorkPool&)=delete;
    ~WorkPool(){
        if(forked()){(void)s_.release();return;}
        s_->stop();
    }
    std::size_t workers()const noexcept{return forked()?1:s_->threads.size()+1;}
    // Native host callbacks must be thread-safe, not invoke the same pool,
    // and not destroy a pool while run() is active. Blocks processed once
    // unless a callback throws, in which case all workers join the barrier.
    // In a forked child the pool has no workers and runs blocks serially on
    // the calling thread without touching inherited locks.
    template<class F> void run(std::size_t blocks,F&& fn){
        need(blocks<=max_blocks,"work block limit");
        if(!blocks)return;
        if(forked()){for(std::size_t i=0;i<blocks;++i)fn(i);return;}
        Shared& s=*s_;
        std::lock_guard<std::mutex> serial(s.invocation);
        {
            std::lock_guard<std::mutex> g(s.state);
            s.task=std::forward<F>(fn);s.count=blocks;s.remaining=s.threads.size();
            s.error=nullptr;s.failed.store(false,std::memory_order_relaxed);s.next.store(0,std::memory_order_relaxed);
            ++s.generation;
        }
        s.changed.notify_all();s.consume();
        std::unique_lock<std::mutex> g(s.state);
        s.completed.wait(g,[&]{return s.remaining==0;});
        s.task=nullptr;auto error=s.error;g.unlock();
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
