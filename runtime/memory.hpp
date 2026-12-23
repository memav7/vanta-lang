#pragma once
// Vanta native bounded batch-scratch memory.
// Host-only PMR resource: scope temporary objects before rollback/reset.
// It is intentionally not a GC, not thread-safe, and does not erase secrets.
#include <algorithm>
#include <cstddef>
#include <memory>
#include <memory_resource>
#include <new>

namespace vam {
class ScratchArena final : public std::pmr::memory_resource {
public:
    static constexpr std::size_t max_capacity = 64u * 1024u * 1024u;

    explicit ScratchArena(std::size_t capacity)
        : capacity_(checked_capacity(capacity)),
          storage_(new std::byte[capacity_]) {}
    ScratchArena(const ScratchArena&) = delete;
    ScratchArena& operator=(const ScratchArena&) = delete;
    ScratchArena(ScratchArena&&) = delete;
    ScratchArena& operator=(ScratchArena&&) = delete;

    std::size_t capacity() const noexcept { return capacity_; }
    std::size_t used() const noexcept { return used_; }
    std::size_t peak_used() const noexcept { return peak_; }
    std::size_t allocations() const noexcept { return allocations_; }

    // Call only after every allocation in the region is no longer live.
    // Deallocation is deferred until rollback/reset; no fallback to heap.
    void reset() noexcept { used_ = 0; }
private:
    friend class ScratchScope;
    static std::size_t checked_capacity(std::size_t capacity) {
        if (!capacity || capacity > max_capacity) throw std::bad_alloc();
        return capacity;
    }
    void rollback(std::size_t checkpoint) noexcept {
        // Nested scopes must obey LIFO order and their objects be destroyed
        // before the scope. A reset inside a live scope is a caller error.
        if (checkpoint <= used_) used_ = checkpoint;
    }
    void* do_allocate(std::size_t bytes, std::size_t alignment) override {
        if (!alignment || alignment > alignof(std::max_align_t)
            || (alignment & (alignment-1)) != 0) throw std::bad_alloc();
        bytes = std::max<std::size_t>(bytes, 1);
        if (bytes > capacity_ - used_) throw std::bad_alloc();
        void* position = storage_.get() + used_;
        auto remaining = capacity_ - used_;
        if (!std::align(alignment, bytes, position, remaining)) throw std::bad_alloc();
        used_ = capacity_ - remaining + bytes;
        peak_ = std::max(peak_, used_);
        ++allocations_;
        return position;
    }
    void do_deallocate(void*, std::size_t, std::size_t) noexcept override {}
    bool do_is_equal(const std::pmr::memory_resource& other) const noexcept override {
        return this == &other;
    }
    std::size_t capacity_;
    std::unique_ptr<std::byte[]> storage_;
    std::size_t used_ = 0, peak_ = 0, allocations_ = 0;
};

// Declare this *before* scratch PMR containers. C++ destroys the later
// containers first; the scope then reclaims their storage even on exceptions.
class ScratchScope final {
    ScratchArena& arena_;
    std::size_t checkpoint_;
public:
    explicit ScratchScope(ScratchArena& arena) noexcept
        : arena_(arena), checkpoint_(arena.used()) {}
    ScratchScope(const ScratchScope&) = delete;
    ScratchScope& operator=(const ScratchScope&) = delete;
    ~ScratchScope() { arena_.rollback(checkpoint_); }
};
} // namespace vam
