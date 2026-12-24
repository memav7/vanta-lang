#pragma once

// Linux strict VM profile installed before parsing guest bytes. This default-
// deny policy is defense in depth, not a certified kernel sandbox.
#if defined(__linux__) && (defined(__x86_64__) || defined(__aarch64__)) && \
    __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__ && !defined(__ILP32__)
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <vector>

namespace vvm::isolation {
inline bool install_strict() {
    if (::prctl(PR_SET_NO_NEW_PRIVS,1UL,0UL,0UL,0UL)!=0) return false;
    if (::prctl(PR_SET_DUMPABLE,0UL,0UL,0UL,0UL)!=0) return false;
    std::vector<sock_filter> code;
    const auto deny=SECCOMP_RET_ERRNO|static_cast<std::uint32_t>(EPERM);
    const auto allow=SECCOMP_RET_ALLOW;
    const auto stmt=[&](std::uint16_t op,std::uint32_t k){code.push_back({op,0,0,k});};
    const auto jump=[&](std::uint16_t op,std::uint32_t k,std::uint8_t yes,std::uint8_t no){code.push_back({op,yes,no,k});};
    const auto direct=[&](std::uint32_t nr,std::uint32_t action){jump(BPF_JMP|BPF_JEQ|BPF_K,nr,0,1);stmt(BPF_RET|BPF_K,action);};
    const auto arg=[&](unsigned n,unsigned hi=0){return static_cast<std::uint32_t>(offsetof(seccomp_data,args)+n*sizeof(std::uint64_t)+hi*4);};
    stmt(BPF_LD|BPF_W|BPF_ABS,offsetof(seccomp_data,arch));
#if defined(__x86_64__)
    constexpr auto arch=AUDIT_ARCH_X86_64;
#else
    constexpr auto arch=AUDIT_ARCH_AARCH64;
#endif
    jump(BPF_JMP|BPF_JEQ|BPF_K,arch,1,0);
    stmt(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS);
    stmt(BPF_LD|BPF_W|BPF_ABS,offsetof(seccomp_data,nr));

    // clone3 takes a pointer argument BPF cannot safely inspect. Encourage
    // glibc's clone fallback; allow exactly the ordinary pthread flag set.
#ifdef SYS_clone3
    direct(SYS_clone3,SECCOMP_RET_ERRNO|ENOSYS);
#endif
    constexpr std::uint32_t pthread_flags=CLONE_VM|CLONE_FS|CLONE_FILES|CLONE_SIGHAND|
        CLONE_THREAD|CLONE_SYSVSEM|CLONE_SETTLS|CLONE_PARENT_SETTID|CLONE_CHILD_CLEARTID;
    jump(BPF_JMP|BPF_JEQ|BPF_K,SYS_clone,0,6);
    stmt(BPF_LD|BPF_W|BPF_ABS,arg(0,1));
    jump(BPF_JMP|BPF_JEQ|BPF_K,0,0,3);
    stmt(BPF_LD|BPF_W|BPF_ABS,arg(0));
    jump(BPF_JMP|BPF_JEQ|BPF_K,pthread_flags,0,1);
    stmt(BPF_RET|BPF_K,allow);
    stmt(BPF_RET|BPF_K,deny);

    // Deny creation of executable mappings; the trusted loader already ran.
    for (auto nr:{SYS_mmap,SYS_mprotect}) {
        jump(BPF_JMP|BPF_JEQ|BPF_K,static_cast<std::uint32_t>(nr),0,4);
        stmt(BPF_LD|BPF_W|BPF_ABS,arg(2));
        jump(BPF_JMP|BPF_JSET|BPF_K,PROT_EXEC,1,0);
        stmt(BPF_RET|BPF_K,allow);
        stmt(BPF_RET|BPF_K,deny);
    }

    // No path access, sockets, IPC creation, external signals, exec, pidfd,
    // io_uring, ptrace, namespace or mount syscalls are allowed.
    for(auto nr:{SYS_read,SYS_write,SYS_readv,SYS_writev,SYS_close,SYS_lseek,
                 SYS_fstat,SYS_brk,SYS_munmap,SYS_mremap,SYS_madvise,
                 SYS_futex,SYS_set_robust_list,SYS_rt_sigaction,SYS_rt_sigprocmask,
                 SYS_rt_sigreturn,SYS_sigaltstack,SYS_sched_getaffinity,SYS_sched_yield,
                 SYS_clock_gettime,SYS_clock_nanosleep,SYS_nanosleep,SYS_getpid,SYS_gettid,
                 SYS_exit,SYS_exit_group,SYS_getrandom}) direct(static_cast<std::uint32_t>(nr),allow);
#ifdef SYS_rseq
    direct(SYS_rseq,allow);
#endif
    stmt(BPF_RET|BPF_K,deny);
    sock_fprog prog{static_cast<unsigned short>(code.size()),code.data()};
    // Synchronize even if a future trusted bootstrap adds threads. Failure to
    // install on every thread is a launch failure, never a weaker profile.
    return ::syscall(SYS_seccomp,SECCOMP_SET_MODE_FILTER,SECCOMP_FILTER_FLAG_TSYNC,&prog)==0;
}
}
#else
namespace vvm::isolation { inline bool install_strict() { return false; } }
#endif
