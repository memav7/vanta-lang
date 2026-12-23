#pragma once

#include "vvm.hpp"
#include "work_pool.hpp"
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <thread>
#include <vector>

namespace vvm {

// This is a deliberately narrow native compute primitive, not an arbitrary
// bytecode callback scheduler. No worker ever executes user-supplied code.
inline constexpr std::size_t max_parallel_workers = 8;
inline constexpr std::size_t max_parallel_items = 100'000;
inline constexpr std::int64_t square_i64_limit = 3'037'000'499LL;

namespace detail {

class JoinThreads final {
    std::vector<std::thread>& threads_;
public:
    explicit JoinThreads(std::vector<std::thread>& threads) noexcept
        : threads_(threads) {}
    JoinThreads(const JoinThreads&) = delete;
    JoinThreads& operator=(const JoinThreads&) = delete;
    ~JoinThreads() noexcept {
        // All entries belong to this invocation; the calling thread is never
        // inserted into the vector. Only successfully started workers appear.
        for (auto& thread : threads_)
            if (thread.joinable()) thread.join();
    }
};

} // namespace detail

// Ordered map: square each signed integer, or reject the whole operation.
// The calling thread participates; total concurrent threads, including the
// caller, cannot exceed the requested worker count or max_parallel_workers.
// The two O(n) vectors (input + output) are caller-owned / primitive-owned
// respectively; the VM adapter must account for both when converting values
// and constructing an immutable result.
inline std::vector<std::int64_t> parallel_squares(
        const std::vector<std::int64_t>& values, std::size_t workers = 4) {
    if (workers == 0 || workers > max_parallel_workers)
        throw Error("parallel worker limit exceeded");
    if (values.size() > max_parallel_items)
        throw Error("parallel item limit exceeded");
    if (values.empty()) return {};
    try {
    // Both AOT and VM call this helper. Small work should not construct
    // workers, atomics or task state; explicit worker=1 is serial too.
    if(values.size()<16384 || workers==1){
        std::vector<std::int64_t> result;result.reserve(values.size());
        for(auto x:values){
            if(x < -square_i64_limit || x > square_i64_limit)throw Error("parallel square overflow");
            result.push_back(x*x);
        }
        return result;
    }

        std::vector<std::int64_t> result(values.size());
        const std::size_t partitions = std::min(workers, values.size());
        std::atomic<bool> overflow{false};

        // Equal-sized disjoint contiguous ranges, with remainder distributed
        // across the first partitions. Workers do not allocate or throw.
        const auto process = [&](std::size_t segment) noexcept {
            const auto chunk_size = values.size() / partitions;
            const auto remainder = values.size() % partitions;
            const auto begin = segment * chunk_size + std::min(segment, remainder);
            const auto end = begin + chunk_size + (segment < remainder ? 1 : 0);
            for (std::size_t i = begin; i < end; ++i) {
                if (overflow.load(std::memory_order_relaxed)) return;
                const auto value = values[i];
                // The bound is floor(sqrt(INT64_MAX)). Check before multiplication,
                // including INT64_MIN; do not negate the input or call abs().
                if (value < -square_i64_limit || value > square_i64_limit) {
                    overflow.store(true, std::memory_order_relaxed);
                    return;
                }
                result[i] = value * value;
            }
        };

        if(partitions==1) process(0);
        else if(workers==4) vd::defaultWorkPool().run(partitions,process);
        else {
            std::vector<std::thread> threads;
            threads.reserve(partitions - 1);
            const detail::JoinThreads join(threads);
            for (std::size_t i = 1; i < partitions; ++i) {
                threads.emplace_back(process, i);
            }
            process(0);
        } // all started workers joined, even if another launch throws

        if (overflow.load(std::memory_order_relaxed))
            throw Error("parallel square overflow");
        return result;

    } catch (const Error&) {
        throw;
    } catch (...) {
        // Never expose implementation/system exception details or input values.
        throw Error("parallel execution failed");
    }
}

} // namespace vvm
