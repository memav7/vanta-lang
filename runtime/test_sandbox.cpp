#include "sandbox.hpp"
#include <cstdio>

#if defined(__linux__) && (defined(__x86_64__) || defined(__aarch64__)) && \
    __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__ && !defined(__ILP32__)
#include <atomic>
#include <fcntl.h>
#include <signal.h>
#include <sys/socket.h>
#include <thread>

namespace {
bool denied(long value) { return value == -1 && errno == EPERM; }
int fail(const char* probe) {
    std::fprintf(stderr, "FAIL strict sandbox: %s (errno=%d)\n", probe, errno);
    return 1;
}
}

int main() {
    // Ensure the tested path was available before confinement; never create it.
    const int fd = ::open("/dev/null", O_RDONLY);
    if (fd < 0) return fail("baseline open");
    ::close(fd);
    if (!vvm::isolation::install_strict()) return fail("install policy");

    if (!denied(::syscall(SYS_openat, AT_FDCWD, "/dev/null", O_RDONLY, 0)))
        return fail("filesystem open");
    if (!denied(::syscall(SYS_socket, AF_INET, SOCK_STREAM, 0)))
        return fail("network socket");
    // The process-style clone is forbidden; if a faulty filter allowed it,
    // make the child exit immediately without running any additional test code.
    const long child = ::syscall(SYS_clone, SIGCHLD, 0, 0, 0, 0);
    if (child == 0) ::_exit(99);
    if (!denied(child)) return fail("process clone");
    char nonexistent[] = "/vanta-test-does-not-exist";
    char* argv[] = {nonexistent, nullptr};
    char* env[] = {nullptr};
    if (!denied(::syscall(SYS_execve, nonexistent, argv, env)))
        return fail("process exec");
    if (!denied(::syscall(SYS_kill, ::getpid(), 0)))
        return fail("process signal");

    void* memory = ::mmap(nullptr, 4096, PROT_READ | PROT_WRITE,
                         MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED) return fail("anonymous heap mapping");
    if (!denied(::mprotect(memory, 4096, PROT_READ | PROT_EXEC)))
        return fail("executable mapping protection");
    if (::munmap(memory, 4096) != 0) return fail("unmap");
    if (::mmap(nullptr, 4096, PROT_READ | PROT_EXEC,
               MAP_PRIVATE | MAP_ANONYMOUS, -1, 0) != MAP_FAILED || errno != EPERM)
        return fail("executable mmap");

    // Fixed pthread clone flags are permitted; descendants inherit policy.
    std::atomic<bool> thread_denied{false};
    try {
        std::thread t([&] {
            thread_denied.store(denied(::syscall(SYS_openat, AT_FDCWD,
                "/dev/null", O_RDONLY, 0)));
        });
        t.join();
    } catch (...) { return fail("pthread creation"); }
    if (!thread_denied.load()) return fail("thread policy inheritance");
    std::puts("PASS strict sandbox filesystem/network/process/W+X denial and pthread inheritance");
    return 0;
}
#else
int main() {
    if (vvm::isolation::install_strict()) return 1;
    std::puts("PASS strict sandbox fails closed on unsupported platform");
    return 0;
}
#endif
