# Native process containment

Use the `vanta.isolation.run_isolated` host API for guest VM programs. It
launches a new process with a minimal environment, private working directory,
bounded input/output, CPU, wall-clock and descriptor limits. It does not pass
operator credentials or host capabilities into the guest. The selected VVM
executable and its libraries must be trusted and installed in administrator-
controlled paths; never choose them using request data or load an untrusted
binary. Do not share a writable source/build directory with untrusted tenants.

```python
from vanta.bytecode import compile_source
from vanta.isolation import run_isolated, IsolatedFailure

artifact = compile_source('fn main() { print(6 * 7); }').encode()
try:
    result = run_isolated(artifact, timeout=2, steps=100_000,
                          allocation_mib=32, process_mib=256)
except IsolatedFailure as error:
    # Stable sanitized categories; never log guest bytes or secrets.
    print(error.code.value)
else:
    print(result.stdout)
```

## Strict policy (default)

Supported on little-endian Linux x86-64 and AArch64 where the kernel supports
seccomp-BPF filter installation with thread synchronization. The trusted
dynamic loader opens the input artifact before restriction and no guest bytes
are parsed until the native runtime installs its policy. The launcher closes
inherited application descriptors; the VVM retains the input descriptor,
standard output/error descriptors and `/dev/null` input. The native policy sets
`no_new_privs`, disables core dumpability and applies a default-deny syscall
allowlist (architecture checked). It denies new path access, sockets, process
creation/exec, external signals, IPC creation, privilege escalation, and new
executable mappings. The allowlist permits ordinary memory management, I/O on
already-open descriptors, timers, futexes, and standard pthread creation with
the exact thread clone flags; created threads inherit the filter. Linux
`RLIMIT_AS` bounds address space; this is not an RSS guarantee. VM logical
allocation and computational budgets continue to apply. If kernel setup or
platform support is unavailable the API fails with `POLICY_UNAVAILABLE`, and
never retries a guest under weaker settings.

`make native-tests` includes native policy denial checks, with explicit
unsupported-platform behavior; `tests/test_v10_isolation.py` checks actual
guest code, SIMD, parallel native kernels, malformed input and output limits.
The native CLI supports `vvm run FILE.vbc --sandbox strict`, but its direct
call is a trusted-host CLI: the caller must independently constrain resource
limits and first close inherited file descriptors. Prefer `run_isolated`.

## Trusted fallback

`run_isolated(artifact, strict=False)` explicitly requests a resource-only POSIX
launcher; it has no syscall, filesystem or network policy. On non-Linux hosts
(including macOS) it also does not impose an OS address-space cap: the Linux
virtual allocation limit is incompatible with typical Darwin dynamic-loader
shared-cache mappings. `process_mib` therefore applies only on Linux; the VM
allocation accounting, CPU, wall-clock and output/file limits remain active.
Use this fallback **only with trusted workloads** and provide an external
OS/container memory limit if needed. An unsupported strict launch does not
implicitly select this fallback.

## Operational boundaries and remaining validation

Strict mode is defense in depth, not a security certification. It does not
contain kernel vulnerabilities, speculative side channels, same-UID attacks,
the trusted loader/library startup, or bugs in the parent process. Native
threads still consume host resources; enforce cgroup memory, PID, CPU and
concurrency limits per worker/tenant; run in a dedicated least-privilege UID,
isolated container and filesystem/network namespaces. The C embedding ABI,
Python interpreter, AOT generated binaries and host HTTP/database capability
adapters do **not** automatically inherit the strict VM restrictions. External
capabilities should stay in the trusted host and communicate only explicitly
validated input/output with the guest.

The checked Linux x86-64 test result does not establish macOS, Linux arm64,
all libc implementations or every kernel configuration; keep CI and an
independent isolation review as release gates. The resource-only Darwin
fallback must be separately exercised on the relevant runners.
