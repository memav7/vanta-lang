#pragma once
// Native stack guard for the VM. Guest calls recurse on the host thread's
// native stack, so a host thread with a small stack (musl defaults to
// 128 KiB) could overflow and crash the host even within frame_depth. The VM
// instead compares its current frame address with the thread's stack floor
// plus a safety margin before each guest call, and raises a normal runtime
// error when too little stack remains (as V8 and wasmtime do).
#include <cstddef>
#include <cstdint>
#if defined(__linux__) || defined(__APPLE__)
#include <pthread.h>
#endif

namespace vvm::stack_guard {
// Room kept free below the deepest guest call for native operations, error
// unwinding and sanitizer instrumentation, which enlarges frames.
#if defined(__SANITIZE_ADDRESS__)
constexpr std::size_t Margin = 256 * 1024;
#elif defined(__has_feature)
#if __has_feature(address_sanitizer)
constexpr std::size_t Margin = 256 * 1024;
#else
constexpr std::size_t Margin = 64 * 1024;
#endif
#else
constexpr std::size_t Margin = 64 * 1024;
#endif

// Lowest address of the calling thread's stack, or 0 if the platform can't
// say (the guard is then off and only frame_depth applies, as before).
// Computed once per thread: on Linux the main thread's bounds come from
// /proc/self/maps, which is slow and unavailable under the strict sandbox.
inline std::uintptr_t thread_stack_low() noexcept {
    thread_local const std::uintptr_t low = [] () noexcept -> std::uintptr_t {
#if defined(__APPLE__)
        const pthread_t self = pthread_self();
        const auto top = reinterpret_cast<std::uintptr_t>(pthread_get_stackaddr_np(self));
        const auto size = static_cast<std::uintptr_t>(pthread_get_stacksize_np(self));
        return size < top ? top - size : 0;
#elif defined(__linux__)
        pthread_attr_t attr;
        if (pthread_getattr_np(pthread_self(), &attr) != 0) return 0;
        void* addr = nullptr;
        std::size_t size = 0;
        const int rc = pthread_attr_getstack(&attr, &addr, &size);
        pthread_attr_destroy(&attr);
        return rc == 0 ? reinterpret_cast<std::uintptr_t>(addr) : 0;
#else
        return 0;
#endif
    }();
    return low;
}

// The address below which a guest call must not start, or 0 for no guard.
inline std::uintptr_t floor() noexcept {
    const auto low = thread_stack_low();
    return low ? low + Margin : 0;
}

// Uses the frame address rather than a local's address, because
// AddressSanitizer can move locals to a heap "fake stack".
inline bool enough(std::uintptr_t floor_address) noexcept {
    return floor_address == 0 ||
           reinterpret_cast<std::uintptr_t>(__builtin_frame_address(0)) > floor_address;
}
}  // namespace vvm::stack_guard
