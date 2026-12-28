#pragma once
// Fixed-capacity scheduler for guest CPU batches. Guest workers are verified
// leaf-of-scheduling operations: they may not submit jobs to this pool.
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstddef>
#include <functional>
#include <memory>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

namespace vd {
class AsyncPool {
    using Task=std::function<void(std::size_t,const std::atomic<bool>&)>;
    struct State {
        const Task task;
        std::atomic<bool> cancelled{false};
        std::mutex mutex;
        std::condition_variable completed;
        std::size_t remaining;
        State(std::size_t n,Task fn):task(std::move(fn)),remaining(n){}
        void finish(std::size_t n=1) noexcept {
            std::lock_guard<std::mutex> lock(mutex);
            remaining-=n;
            if(!remaining)completed.notify_all();
        }
        void wait() noexcept {
            std::unique_lock<std::mutex> lock(mutex);
            completed.wait(lock,[&]{return remaining==0;});
        }
    };
    struct Job {std::shared_ptr<State> state;std::size_t index=0;};
public:
    static constexpr std::size_t max_batch=32,max_outstanding=128,max_workers=4;
private:
    std::mutex mutex_;
    std::condition_variable changed_;
    std::array<Job,max_outstanding> queue_{};
    std::size_t queued_=0,outstanding_=0;
    bool stopping_=false;
    std::vector<std::thread> threads_;
    void worker() noexcept {
        for(;;) {
            Job job;
            {
                std::unique_lock<std::mutex> lock(mutex_);
                changed_.wait(lock,[&]{return stopping_||queued_;});
                if(!queued_)return;
                job=std::move(queue_[0]);
                for(std::size_t i=1;i<queued_;++i)queue_[i-1]=std::move(queue_[i]);
                queue_[--queued_]={};
            }
            if(!job.state->cancelled.load(std::memory_order_acquire)){
                try {job.state->task(job.index,job.state->cancelled);}
                catch(...) {job.state->cancelled.store(true,std::memory_order_release);}
            }
            {
                std::lock_guard<std::mutex> lock(mutex_);
                --outstanding_;
            }
            job.state->finish();
        }
    }
    void stop() noexcept {
        {std::lock_guard<std::mutex> lock(mutex_);stopping_=true;}
        changed_.notify_all();
        for(auto& t:threads_)if(t.joinable())t.join();
    }
    // Cancel and remove queued jobs promptly. Active jobs cooperate by
    // polling cancelled. The handle does not release captures until all
    // callbacks have stopped.
    void cancel(const std::shared_ptr<State>& state) noexcept {
        state->cancelled.store(true,std::memory_order_release);
        std::size_t removed=0;
        {
            std::lock_guard<std::mutex> lock(mutex_);
            std::size_t dst=0;
            for(std::size_t i=0;i<queued_;++i){
                if(queue_[i].state==state){++removed;continue;}
                if(dst!=i)queue_[dst]=std::move(queue_[i]);
                ++dst;
            }
            for(std::size_t i=dst;i<queued_;++i)queue_[i]={};
            queued_=dst;outstanding_-=removed;
        }
        if(removed)state->finish(removed);
        state->wait();
    }
public:
    class Batch {
        friend class AsyncPool;
        AsyncPool* pool_=nullptr;
        std::shared_ptr<State> state_;
        Batch(AsyncPool* pool,std::shared_ptr<State> state):pool_(pool),state_(std::move(state)){}
    public:
        Batch()=default;
        Batch(const Batch&)=delete;Batch& operator=(const Batch&)=delete;
        Batch(Batch&& other) noexcept:pool_(other.pool_),state_(std::move(other.state_)){}
        Batch& operator=(Batch&& other) noexcept {
            if(this!=&other){cancel();pool_=other.pool_;state_=std::move(other.state_);}
            return *this;
        }
        ~Batch(){cancel();}
        void cancel() noexcept {if(state_){pool_->cancel(state_);state_.reset();}}
        // Poll the caller's host deadline/cancellation while queued or
        // executing. Any exception cancels pending work before it escapes.
        template<class Poll> bool join(Poll poll){
            if(!state_)return true;
            try {
                for(;;){
                    poll();
                    std::unique_lock<std::mutex> lock(state_->mutex);
                    if(state_->completed.wait_for(lock,std::chrono::milliseconds(2),[&]{return state_->remaining==0;}))break;
                }
                poll();
            } catch(...) {cancel();throw;}
            const bool ok=!state_->cancelled.load(std::memory_order_acquire);
            state_.reset();
            return ok;
        }
        bool join(){return join([]{});}
    };
    explicit AsyncPool(std::size_t workers) {
        if(!workers||workers>max_workers)throw std::runtime_error("invalid async worker count");
        try {threads_.reserve(workers);for(std::size_t i=0;i<workers;++i)threads_.emplace_back([this]{worker();});}
        catch(...){stop();throw;}
    }
    AsyncPool(const AsyncPool&)=delete;AsyncPool& operator=(const AsyncPool&)=delete;
    ~AsyncPool(){stop();}
    template<class F> Batch submit(std::size_t n,F&& fn){
        if(n>max_batch)throw std::runtime_error("async batch exceeds 32 jobs");
        if(!n)return {};
        auto state=std::make_shared<State>(n,Task(std::forward<F>(fn)));
        {
            std::lock_guard<std::mutex> lock(mutex_);
            // Admission is all-or-nothing, inclusive of active jobs.
            // Never block host invocations behind an unbounded queue.
            if(stopping_||n>max_outstanding-outstanding_)throw std::runtime_error("async scheduler capacity exceeded");
            for(std::size_t i=0;i<n;++i)queue_[queued_++]={state,i};
            outstanding_+=n;
        }
        changed_.notify_all();
        return Batch(this,std::move(state));
    }
};
inline AsyncPool& guestAsyncPool(){
    static AsyncPool pool(std::max<std::size_t>(1,std::min<std::size_t>(AsyncPool::max_workers,std::thread::hardware_concurrency())));
    return pool;
}
}
