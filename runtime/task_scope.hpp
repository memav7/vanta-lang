#pragma once
// Trusted host-owned structured task scope. Guest code has no implicit
// authority to spawn threads. All invocations share immutable verified code;
// each child has a deterministic partition of the scope's resource limits.
#include "vvm.hpp"
#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <optional>
#include <sstream>
#include <thread>

namespace vvm {
class TaskScope {
public:
    struct Result { HostValue value; std::string output; };
    static constexpr std::size_t max_tasks=32,max_workers=8;
private:
    using Clock=std::chrono::steady_clock;
    struct Job {
        std::string name;
        std::vector<HostValue> args;
        std::optional<Result> result;
        bool done=false;
        bool consumed=false;
    };
    const PreparedProgram program_;
    const std::size_t capacity_;
    const std::thread::id owner_=std::this_thread::get_id();
    const Clock::time_point deadline_;
    Limits share_;
    std::atomic<bool> cancelled_{false};
    std::mutex mutex_;
    std::condition_variable work_, ready_;
    std::vector<Job> jobs_;
    std::vector<std::thread> workers_;
    std::size_t next_=0,finished_=0;
    bool closed_=false,failed_=false,stopping_=false;
    void owner() const {if(std::this_thread::get_id()!=owner_)throw Error("task scope owner required");}
    void worker() noexcept {
        for(;;) {
            std::unique_lock<std::mutex> lock(mutex_);
            work_.wait(lock,[&]{return stopping_||next_<jobs_.size();});
            if(stopping_)return;
            auto i=next_++;
            auto& job=jobs_[i]; // capacity pre-reserved; never relocated
            lock.unlock();
            std::optional<Result> result;
            try {
                auto now=Clock::now();
                if(cancelled_.load(std::memory_order_relaxed)||now>=deadline_)throw Cancelled("task cancelled");
                auto limits=share_;
                const auto ms=std::chrono::duration_cast<std::chrono::milliseconds>(deadline_-now).count();
                limits.timeout_ms=static_cast<std::uint64_t>(std::max<std::int64_t>(1,ms));
                std::ostringstream out;
                auto value=invoke(program_,job.name,job.args,out,limits);
                if(cancelled_.load(std::memory_order_relaxed)||Clock::now()>=deadline_)throw Cancelled("task cancelled");
                result.emplace(Result{std::move(value),out.str()});
            } catch(...) {
                // No child error text or partial output escapes the scope.
                cancelled_.store(true,std::memory_order_relaxed);
            }
            lock.lock();
            if(!result)failed_=true;
            job.result=std::move(result);job.done=true;++finished_;
            ready_.notify_all();
        }
    }
    void stop() noexcept {
        cancelled_.store(true,std::memory_order_relaxed);
        {std::lock_guard<std::mutex> lock(mutex_);stopping_=true;closed_=true;}
        work_.notify_all();ready_.notify_all();
        for(auto& w:workers_)if(w.joinable())w.join();
    }
    static Clock::time_point deadline(const Limits& l) {
        if(!l.timeout_ms||l.timeout_ms>30000||l.cancel)throw Error("task scope requires 1..30000 ms timeout and owns cancellation");
        return Clock::now()+std::chrono::milliseconds(l.timeout_ms);
    }
public:
    TaskScope(PreparedProgram program,Limits total,std::size_t capacity=8,std::size_t workers=4)
        : program_(std::move(program)),capacity_(capacity),deadline_(deadline(total)),share_(total) {
        if(!capacity||capacity>max_tasks||!workers||workers>max_workers||workers>capacity)
            throw Error("task scope capacity or worker limit");
        if(total.steps<capacity||total.allocation_bytes<capacity||total.output_bytes<capacity||
           total.stack_items<capacity||!total.frame_depth||!total.list_items||!total.string_bytes)
            throw Error("task scope total budget too small");
        share_.steps/=capacity;share_.allocation_bytes/=capacity;
        share_.output_bytes/=capacity;share_.stack_items/=capacity;
        share_.cancel=&cancelled_;
        jobs_.reserve(capacity_);workers_.reserve(workers);
        try {for(std::size_t i=0;i<workers;++i) workers_.emplace_back([this]{worker();});}
        catch(...){stop();throw;}
    }
    TaskScope(const TaskScope&)=delete;TaskScope& operator=(const TaskScope&)=delete;
    ~TaskScope(){stop();}
    std::size_t submit(std::string name,std::vector<HostValue> args) {
        owner();
        if(name.empty()||name.size()>128||name.rfind("__v8_",0)==0||args.size()>256)
            throw Error("invalid task invocation");
        const auto* fn=program_.function(name);
        if(!fn||args.size()!=fn->argc)throw Error("invalid task invocation");
        std::size_t bytes=0;
        for(const auto& arg:args) {
            if(arg.text.size()>share_.string_bytes||arg.text.size()>share_.allocation_bytes-bytes)
                throw Error("task input limit");
            bytes+=arg.text.size();
        }
        std::lock_guard<std::mutex> lock(mutex_);
        if(closed_||cancelled_.load(std::memory_order_relaxed)||Clock::now()>=deadline_)throw Cancelled("task scope closed or cancelled");
        if(jobs_.size()>=capacity_)throw Error("task capacity exceeded");
        const auto i=jobs_.size();
        jobs_.push_back(Job{std::move(name),std::move(args),std::nullopt,false,false});
        work_.notify_one();
        return i;
    }
    // Single-use result retrieval. Other children continue executing.
    Result await(std::size_t id) {
        owner();
        std::unique_lock<std::mutex> lock(mutex_);
        if(id>=jobs_.size()||jobs_[id].consumed)throw Error("invalid or consumed task handle");
        ready_.wait(lock,[&]{return jobs_[id].done;});
        if(failed_||cancelled_.load(std::memory_order_relaxed)||!jobs_[id].result)throw Cancelled("task scope failed or cancelled");
        jobs_[id].consumed=true;
        return std::move(*jobs_[id].result);
    }
    // The owner must join for successful completion. Destruction always
    // cancels remaining tasks and joins all worker threads.
    void join() {
        owner();
        std::unique_lock<std::mutex> lock(mutex_);
        closed_=true;ready_.wait(lock,[&]{return finished_==jobs_.size();});
        bool failed=failed_||cancelled_.load(std::memory_order_relaxed);
        lock.unlock();
        if(failed)throw Cancelled("task scope failed or cancelled");
    }
    void cancel() noexcept {cancelled_.store(true,std::memory_order_relaxed);work_.notify_all();}
};
}
