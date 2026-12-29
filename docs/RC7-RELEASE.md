# Vanta 1.0.0-rc7 — 1.0 Developer Preview

1.0.0-rc7 is the developer preview release candidate for Vanta 1.0. It's
built on RC6, commit `7895363449afb5bcba4eb3d0c4e08d10a933c06c`. An earlier
commit (`d7cec49`) had already set the version to 1.0.0. That was reverted
to 1.0.0-rc7 so the preview can't be confused with the final release.
Version strings go back to 1.0.0 only at GA promotion (GA-PROMOTION.md, step
3). Security policies are unchanged.
The only runtime change is the additive core conversion natives described
below, which are needed for GA usability. RC6 passed all eight public CI jobs in
GitHub Actions run 51519713525. Each Linux x86-64, Linux ARM64, macOS ARM64
and macOS Intel runner passed all 201 Python tests (no skips), native and
portability suites. Both GCC and Clang sanitizer jobs passed, the verifier
completed 100,000 fuzz iterations, and the tested source archive attestation
job succeeded. See https://github.com/memav7/vanta-lang/actions/runs/51519713525.

## Changes since RC6

- **Core conversions** on every engine (interpreter, VVM, AOT, C ABI):
  `intToString`, `floatToString`, `boolToString`, floor division `intDiv`,
  and `truncateToInt`, `floorToInt`, `ceilToInt`, `roundToInt`. They're
  additive natives on the existing `CALL` opcode, so VBC3 and the C ABI v1
  are unchanged. Their names are newly reserved (see COMPATIBILITY.md). The
  shared arithmetic lives in `runtime/numeric.hpp`. They're verified by
  `tests/test_core_conversions.py` (randomized differential tests against
  Python reference arithmetic, identical fault messages and the embedding
  ABI) and by new VVM unit cases that run under the sanitizers.
- **Performance re-measured** on the rc7 candidate, with Rust timed for the
  first time. See RC7-PERFORMANCE.md. These are not the controlled GA
  benchmark.
- **Developer experience:** the language guide (LANGUAGE.md), a nine-step
  tour with golden outputs checked on all engines, and a self-tested
  per-platform developer preview bundle (DEVELOPER-PREVIEW.md), built by a
  new CI job.

## Supported 1.0 scope

- Bounded embedded compute and policy DSL, immutable bindings, typed scalar
  and structured values, checked arithmetic, `Option` and `Result`.
- Python AST interpreter, VBC3 compiler, verified C++17 VVM, trusted AOT
  backend for its documented subset, C embedding ABI v1 and Python wrapper.
- VBC2 historical artifact migration, VPK1/VCL1 wire formats, checked SIMD,
  compression, packed data, reusable parallel kernels and resource budgets.
- Trusted host capability APIs, secure HTTPS/CSRF/SSRF controls, bounded
  authenticated streams, scoped credentials, restricted file sanitization,
  SQLite and tested DuckDB read integration; optional vendor adapters remain
  subject to service-specific deployment and integration validation.
- Strict Linux subprocess seccomp containment is an additional defense;
  macOS resource-only execution is available for trusted workloads only.
  See GA-ISOLATION.md, SECURITY.md and COMPATIBILITY.md.
- Source inventory, offline signed advisory/manifest verification and
  patch-staging tools; these are not live CVE coverage or automatic production
  patching guarantees.

General-purpose language parity with Java/Rust/C++, unrestricted IO, full
exception unwinding, production multi-tenant sandbox certification, live
vendor-wide database validation and complete deployed binary SBOM are not
claimed. RC5 benchmark measurements are historical, not a 1.0 performance claim.

## Release state

With the core conversions added, the local Linux x86-64 build (GCC 13,
Python 3.13) passed `bash ci/verify.sh`: all 214 Python tests passed with no
skips, all 17 native suites (VVM execution: 64 checks) and the portability
regressions passed. The GCC address and undefined-behaviour sanitizer run
passed, and the changed VVM sources build cleanly under clang with
`-Werror`. The developer preview bundle passed its 26-check self-test after
extraction.

Public CI then passed all 12 jobs on commit
`52b1ddeddcc036f4391b92934b45d8391e569a3a` in GitHub Actions run 52331129718
(https://github.com/memav7/vanta-lang/actions/runs/52331129718), attempt 2:

- Linux x86-64, Linux ARM64, macOS ARM64 and macOS Intel each passed all
  214 Python tests with no skips, including the optional BSON and DuckDB
  driver tests, plus the native and portability suites. The SIMD backends
  exercised were AVX2, NEON and scalar.
- The GCC and Clang address and undefined-behaviour sanitizer jobs passed,
  including the 64 VVM execution checks. The verifier completed 100,000
  libFuzzer iterations.
- The source archive was attested with Sigstore build provenance:
  `vanta-source.zip` sha256
  `2332933a0f5c8e7c377a252dee44f126d08e11b713ed9c845c2f0c5b98f27db8`.
- Developer preview bundles for all four platforms were built, passed their
  26-check self-test after extraction, and were uploaded as workflow
  artifacts.

On the first attempt, both macOS jobs were cancelled before a runner was
assigned. Only those jobs were re-run, without changes. No new runtime
performance or independent security certification is asserted.

The CI evidence above was collected on `52b1dde`, which reported version
1.0.0. The rc7 commit `7aa5c0c`, which changes only version strings, bundle
names, documentation and benchmark results, then passed all 12 jobs on its own
exact commit in run 52364735970 (attempt 2; the macOS ARM developer preview
job was again cancelled before getting a runner and was re-run unchanged).

## Fixes after the rc7 preview commit

- `runtime/aot.hpp`: two signed/unsigned comparisons (`packPages` and
  `zstdDecompress` limits) no longer warn, so AOT builds with `-Werror` work.
  `runtime/immutable_list.hpp` builds a list literal directly in its shared
  storage, which avoids a GCC false-positive `-Wfree-nonheap-object` warning.
  Behavior is unchanged.
- AOT-generated functions mark their parameters `[[maybe_unused]]`, so a
  Vanta function that ignores a parameter compiles cleanly with `-Wextra`.
- CI: the sanitizer jobs compile the generated C++ for every example with
  `-Wall -Wextra -Wpedantic -Werror` on GCC and Clang (`ci/aot-werror.sh`).
  The developer preview job no longer installs OpenSSL on macOS; the bundle
  only needs zstd.
- CI: the macOS steps no longer let Homebrew upgrade the runner's
  preinstalled packages. Homebrew has no Intel macOS bottles, so upgrades
  compiled them from source; the macOS Intel jobs drop from about 50 to about
  10 minutes.
- CI: macOS arm64 was removed from the verify and developer preview matrices
  at maintainer request, because GitHub's runners for it often stalled. It is
  now verified locally on Apple Silicon; see GA-RELEASE-CHECKLIST.md.
- The 1.0 scope is frozen and the full reserved name list is recorded for
  maintainer sign-off in GA-SIGNOFF.md, checked against the compiler by
  `tests/test_reserved_names.py`.
- Security review package (SECURITY-REVIEW.md) for the independent review,
  and libFuzzer targets for VM execution and the native decoders in CI.
- AI pre-review with the ECC `cpp-reviewer` and `security-reviewer` agents
  (SECURITY-REVIEW.md, section 6). It is not the independent review. It found
  no memory corruption and no isolation escape, and two robustness issues:
  - Fixed: a process forked after a parallel native (`parallelSquares` on
    16,384 or more items) hung forever on its next parallel call, ignoring
    `timeout_ms`, and could also hang on exit. `runtime/work_pool.hpp` now
    runs work serially in a forked child and leaves the parent's threads and
    locks alone; `runtime/test_work_pool.cpp` checks it.
  - Fixed: deep recursion could overflow small host thread stacks and crash
    the host (at 128 KiB or less). The VM now checks the remaining native
    stack before each guest call (`runtime/stack_guard.hpp`, Linux and macOS)
    and faults with "native stack limit exceeded"; the 64 KiB gzip, zstd and
    paged-data buffers moved to the heap. `runtime/test_execute.cpp` runs a
    deep program on 64, 96 and 128 KiB threads.

## Benchmark harness

`benchmarks/rc5_run.py` now also times a Java reference
(`benchmarks/NativeReference.java`, identical output to the C++ and Rust
references) with `--require-java`, reporting p95/p99 wall time and peak RSS
like every other engine. Cold-process Java timings are dominated by JVM
startup. The controlled GA benchmark on a dedicated machine has not been run
yet; benchmarks/README.md gives the command.

## Supply chain

CI installs every Python dependency from `ci/requirements.lock`, which pins
the optional extras and the `setuptools` build backend to exact versions and
hashes for Python 3.11+ on Linux and macOS (`pip install --require-hashes`).
Vanta itself still has no required Python dependencies. SUPPLY-CHAIN.md
documents the lock, what a deployed inventory must record and the rollback
runbook for a bad release.

## Live database vendor tests

A new CI job, `live-databases`, starts the vendors' official Docker images
for PostgreSQL 17, MySQL 8.4, MariaDB 11.4, MongoDB 8.0 and Redis 7.4 on the
runner, each requiring TLS with a CA generated for the run, and runs 32 checks
through `vanta.database` and `vanta.nosql` (`ci/live-db.sh`,
`tests/test_live_databases.py`). Public shared databases were not used: they
are read-only, rate-limited and outside our control, so they can't test
writes, transactions, read-only enforcement or certificate validation.

The tests found one adapter bug, now fixed: the MySQL, MariaDB and StarRocks
adapter passed PyMySQL both a verifying TLS context and `ssl_verify_cert` /
`ssl_verify_identity`, and PyMySQL then replaced the context, silently
ignoring the profile's `ca_file`. Verification stayed on against the system
CAs, but servers with a private CA could not be reached. The adapter now
passes only the context; `tests/test_database_v7.py` checks this without a
server. `driver_status()` now reports these five drivers as live-tested.

This is a release candidate, not a declaration of independent security
certification. The final 1.0.0 commit must pass public CI and artifact
provenance again before it is tagged. Independent security review and operational
deployment sign-off are still outstanding; see GA-RELEASE-CHECKLIST.md and
GA-PROMOTION.md. No final tag is created or moved automatically.
