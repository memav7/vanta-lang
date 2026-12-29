# Independent security review package

This page is the starting point for the independent security review that
Vanta 1.0 GA requires (see GA-RELEASE-CHECKLIST.md, "Security review" and
"Isolation"). It sets out what to review, the threat model, where the attack
surface is, what evidence already exists and the gaps the maintainers already
know about. It makes no claim that the code is secure.

- **Review baseline:** commit `469a657` on `main` (1.0.0-rc7 developer
  preview plus GA Phase 0), which passed all 10 CI jobs in GitHub Actions run
  52601532543. Findings should name this commit or a later one.
- **Language and runtime:** an embedded compute DSL with three engines: a
  Python interpreter, a checked bytecode format (VBC 3) run by a C++17 VM
  (the VVM), and an AOT compiler that emits C++.
- **Report findings** through the private channel in SECURITY.md. Please don't
  open public issues for vulnerabilities.

## 1. Scope

### In scope, priority order

| # | Component | Files | About | Why it matters |
|---|---|---|---|---|
| 1 | Bytecode loader and verifier | `runtime/verify.cpp`, `runtime/vvm.hpp` | 660 lines | First code to touch untrusted bytecode. Must reject every malformed or ill-typed artifact before execution |
| 2 | VM execution | `runtime/execute.cpp`, `runtime/numeric.hpp`, `runtime/memory.hpp`, `runtime/record_value.hpp`, `runtime/immutable_list.hpp` | 1,160 lines | Runs verified bytecode with runtime tag checks, checked arithmetic and resource limits |
| 3 | Native data operations reachable from guest code | `runtime/data.hpp`, `runtime/fast_codec.hpp`, `runtime/columnar.hpp`, `runtime/paged_data.hpp`, `runtime/packed_kernels.hpp`, `runtime/simd.hpp`, `runtime/parallel.hpp`, `runtime/work_pool.hpp`, `runtime/float_text.hpp` | 1,670 lines | Guest code can build arbitrary `Bytes` (for example with `bytesFromHex`) and pass them to decoders: `gzipDecompress`, `zstdDecompress`, `packedDeserialize`, `utf8Decode` and others. Includes SIMD and multithreaded kernels |
| 4 | Linux strict isolation | `runtime/sandbox.hpp`, `vanta/isolation.py` | 170 lines | seccomp-BPF allowlist, `no_new_privs`, descriptor handling and resource limits for `run_isolated`. See GA-ISOLATION.md |
| 5 | C embedding ABI | `runtime/embed.h`, `runtime/embed.cpp` | 330 lines | Host-facing API: loading untrusted bytecode, scalar values in and out, limits, cancellation |
| 6 | Python trusted host APIs | `vanta/security.py`, `vanta/secure_stream.py`, `vanta/database.py`, `vanta/db_bridge.py`, `vanta/nosql.py`, `runtime/tls_transport.hpp` | 2,320 lines | Credential leases, DNS-pinned HTTPS, CSRF, uploads, parameter binding, encrypted streams, TLS over memory BIOs. See RC4-HOST-SECURITY.md |
| 7 | Release and supply chain | `vanta/supply.py`, `vanta/release.py`, `.github/workflows/verify.yml` | 550 lines plus the workflow | Release manifests, advisory checks, Sigstore attestation of the source archive and bundles, the tag-to-draft-release job |

Items 1 to 4 are the core of the review: they decide whether untrusted
bytecode can escape the VM or the isolated process.

### Out of scope

- The Python source interpreter and the AOT compiler as sandboxes. Both run
  only trusted source; they are not untrusted-workload boundaries
  (SECURITY.md).
- The non-Linux "trusted fallback" of `run_isolated` (`strict=False`), which
  is documented as resource limits only.
- Kernel, CPU side-channel and same-UID attacks (GA-ISOLATION.md lists these
  as outside the boundary).
- The vendored Claude Code skills under `.claude/`, which are developer
  tooling and not shipped in bundles.

## 2. Threat model

### Assets

- The host process and machine: memory, files, network, credentials and other
  tenants' data.
- Correct results for honest programs: a malicious input should not change
  another invocation's output.
- Availability: one guest should not exhaust shared resources beyond its
  limits.

### Attackers

| Attacker | Controls | Expected protection |
|---|---|---|
| A. Untrusted bytecode author | Any VBC 3 artifact, including hand-written bytecode that was never produced by the compiler | Verifier rejects malformed artifacts; VM runtime checks and limits contain the rest; strict isolation on Linux as defense in depth |
| B. Untrusted input supplier | Values passed through the C ABI or `run_isolated` to a trusted program | Copied and type-checked at the boundary; size limits |
| C. Untrusted data supplier | Bytes processed by native decoders inside a program | Bounded decoders with output caps and checksums |
| D. Network peer | Responses to the Python host HTTP, database and stream adapters | Host-side validation (item 6) |

### Trust boundaries

```
untrusted bytecode ──► loader ──► verifier ──► VVM execution ──► natives (data, SIMD, threads)
                        └──────────── all inside one process ────────────┘
                                         │
                 run_isolated (Linux strict): seccomp + rlimits + clean fds
                                         │
                              trusted host (Python or C ABI)
                                         │
                       host capabilities: HTTP, DB, streams, secrets
```

Guest code has no direct host capabilities: the VVM exposes only approved
computational natives (no files, network, processes or FFI). Bytecode is
**not** authenticated; signing artifacts and admission control are left to the
deployment (VBC-SPEC.md, "Verifier and runtime boundaries").

### Security claims to test

1. No VBC 3 artifact can cause memory corruption, out-of-bounds access or
   undefined behaviour in the loader, verifier or VM.
2. Every artifact is either rejected by the verifier or runs to a result, a
   clean runtime fault or a limit fault. No crash, hang or unbounded
   allocation.
3. Limits hold: steps, allocation accounting, frame depth, stack items, list
   items, string and output bytes (caps listed in `runtime/embed.h`), plus the
   data-layer caps (16 MiB bytes, 1,000,000 items, 16 MiB zstd window).
4. Decoders reject malformed, truncated, oversized and decompression-bomb
   inputs within their output caps.
5. Under Linux strict isolation the guest process cannot open paths, create
   sockets, run processes, signal other processes or create executable
   mappings, and inherited descriptors are closed.
6. The C ABI copies inputs, validates every field and never exposes guest
   memory to the host after a call returns.
7. Multithreaded natives have no data races and stay within their budgets.

## 3. Existing evidence

All of this ran on the baseline commit in CI run 52601532543 unless noted.

| Evidence | How to reproduce | Notes |
|---|---|---|
| 217 Python tests and native suites, including verifier, execution, memory, SIMD, sandbox and TLS tests | `bash ci/verify.sh` | Linux x86-64, Linux ARM64, macOS x86-64 in CI; macOS arm64 by maintainer-run local tests (see GA-RELEASE-CHECKLIST.md) |
| ASan and UBSan on GCC and Clang for verifier, execution, memory, SIMD and packed kernels | `CXX=clang++ bash ci/sanitize.sh` | 64 VM execution checks include conversion edge cases |
| libFuzzer with ASan and UBSan on three targets, 100,000 runs each per CI run: the verifier (`runtime/fuzz_verify.cpp`), VM execution of bytecode that passes the verifier (`runtime/fuzz_execute.cpp`) and the native decoders with re-encoding checks (`runtime/fuzz_decoders.cpp`) | `VANTA_FUZZ_RUNS=100000 bash ci/fuzz.sh` | The execution and decoder targets were added after the baseline commit, on the same `main` line. Execution is seeded with every example compiled to bytecode. Before review, a longer local run found no crashes: about 774,000 executed programs in 4 minutes and 4.3 million decoder inputs in 3 minutes |
| Strict isolation denial tests | `make native-tests`, `python3 -m unittest tests.test_v10_isolation` | Linux x86-64 and ARM64 |
| AOT runtime headers and generated code compile with `-Werror` on GCC and Clang | `bash ci/aot-werror.sh` | Compiler warnings only; not a security test |
| Source archive and CI bundles attested with Sigstore build provenance | `gh attestation verify FILE --repo memav7/vanta-lang` | Release trust: RELEASE-TRUST.md |

### Building

```sh
sudo apt-get install -y zlib1g-dev libzstd-dev libssl-dev clang
python3 -m venv .venv && . .venv/bin/activate
pip install '.[crypto,compression,inventory,db-mongodb,db-duckdb]'
bash ci/verify.sh
```

`python3 -m vanta compile FILE.vanta -o FILE.vbc` writes bytecode for a
source file, `runtime/build/vvm verify FILE.vbc` checks it and
`runtime/build/vvm run FILE.vbc` runs it. The bytecode is text, so it can be
edited by hand to build malicious artifacts (format in VBC-SPEC.md).

## 4. Known gaps

The maintainers already know about these. The review should judge whether
each one blocks 1.0.

1. **Fuzzing is short and recent.** VM execution and the native decoders
   have been fuzzed only since this package was written, for minutes rather
   than days. The execution fuzzer mutates text bytecode, so most inputs fail
   verification; a structure-aware bytecode generator would reach deeper.
   The VM's one threaded native, `parallelSquares`, is fuzzed but not under
   ThreadSanitizer (`packedParallelDot` is threaded only in AOT builds; the
   VM runs it serially).
2. **The paged data decoder is not fuzzed directly.** gzip, zstd, packed
   (VPK1), column batch (VCL1), UTF-8, ASCII, Latin-1 and hex decoders are;
   paged pages are reached only through unit tests and VM execution.
3. **Bytecode is unauthenticated.** Anyone who can supply bytecode bypasses
   source-only rules, such as immutable bindings and secret-name heuristics.
   The VM must still contain them.
4. **Strict isolation is Linux-only.** macOS has only the resource-limit
   fallback.
5. **The C ABI, AOT binaries and Python host APIs don't inherit the strict
   isolation** (GA-ISOLATION.md, "Operational boundaries").
6. **No memory-safety proof.** The VM is hand-written C++17 that has been
   sanitized and fuzzed, not formally verified.
7. **macOS arm64 is tested locally by a maintainer, not in public CI.**
8. **Live database vendor tests cover five vendors.** CI tests the adapters
   against real PostgreSQL, MySQL, MariaDB, MongoDB and Redis servers with
   TLS (`tests/test_live_databases.py`); ClickHouse, StarRocks, SQL Server,
   Oracle and Databricks are untested live, and no managed cloud service has
   been tested.

## 5. What we ask the reviewer to deliver

- Findings with severity, affected commit and file, reproduction and suggested
  fix.
- A judgement on each security claim in section 2: holds, holds with
  conditions, or broken.
- A judgement on each known gap in section 4: blocks 1.0 or not.
- Any change you recommend to the supported deployment boundary in
  SECURITY.md.

The maintainers will fix or explicitly accept every finding before GA, and
record the result in GA-RELEASE-CHECKLIST.md and GA-SIGNOFF.md. A change to the
VM, verifier, AOT runtime or C ABI after the review starts will be sent to the
reviewer (GA-SIGNOFF.md, "Scope freeze").

## 6. AI pre-review (ECC agents)

Before the independent review, two AI agents from the ECC Claude Code plugin
reviewed commit `1a408ec`: `cpp-reviewer` (memory safety, undefined
behaviour and data races in the verifier, VM and decoders) and
`security-reviewer` (strict isolation, the C ABI, limits and hand-written
bytecode). **This is an AI-assisted pre-review, not the independent review**:
the agents are not independent of the AI-assisted sessions that wrote much of
this code, and no person stands behind their conclusions. Its purpose is to
remove cheap findings before the human review. Each confirmed finding below
was reproduced again by the maintainers' session.

| Finding | Severity | Status |
|---|---|---|
| A process forked after a parallel native (`parallelSquares`, 16,384 or more items) hung forever on its next parallel call; `timeout_ms` did not fire. Found by both agents. The child also hung on exit, because destroying the inherited condition variables waits for workers that don't exist in the child | Medium | Fixed in `runtime/work_pool.hpp`: a pool remembers the process that created it, runs work serially in any other process and leaks, rather than destroys, its threads and locks there. Regression test in `runtime/test_work_pool.cpp` |
| A valid program recursing near `frame_depth` (128), especially followed by a codec native with a 64 KiB stack buffer, overflows host threads with 128 KiB of stack or less and crashes the host. Found by both agents | Low | Fixed: before each guest call the VM compares its frame address with the thread's stack floor plus a 64 KiB margin (256 KiB under ASan) and faults with "native stack limit exceeded" (`runtime/stack_guard.hpp`; Linux and macOS, elsewhere only `frame_depth` applies). The 64 KiB gzip, zstd and paged-data buffers moved to the heap. Regression test in `runtime/test_execute.cpp` on 64, 96 and 128 KiB threads; it segfaults on the old code |

What the agents checked and found sound, by their reports:

- Strict seccomp policy: about 15 escape routes probed (openat2, io_uring,
  ptrace, process_vm_readv, memfd_create, execveat, pidfd_getfd, new user
  namespaces, the x32 and `int 0x80` syscall entry points and others) were
  denied; the filter is installed before any guest byte is read, and a
  failed install never falls back.
- Launcher: no inherited descriptors and only `PATH`, `LANG` and `LC_ALL` in
  the environment.
- C ABI: hostile lengths, NULL pointers, wrong `struct_size` and invalid
  UTF-8 rejected; results are owned copies.
- Verifier and VM: operand, jump, local, arity, stack and list bounds; checked
  arithmetic; native argument checks before unchecked access.
- Decoders: length arithmetic, checksums and output caps.
- Testing: 100,000 generated, mostly well-typed native-call programs under
  ASan and UBSan; 150,000 SIMD against scalar comparisons (AVX-512 path only);
  ThreadSanitizer on concurrent execution with `parallelSquares` and on paged
  data caching. None reported a problem.

Their verdicts on the claims in section 2: claims 1, 2, 3, 5 and 7 hold with
conditions (adequate host stack and fork safety, both since fixed; limits are
logical and the timeout is cooperative; use `run_isolated`); claims 4 and 6
hold.
Not covered: AArch64 and macOS, the Python host adapters, and the AVX2 and
NEON paths at run time.
