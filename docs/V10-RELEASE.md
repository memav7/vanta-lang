# Vanta 1.0.0-rc1
## Release intent
V0.9 hardening and v1.0 language/runtime integration are delivered together in this release candidate. This is an embedded compute and policy DSL, not a general-purpose language or a certified sandbox. A stable 1.0 GA requires further work and external validation.

## Issue resolution
| Review item | RC status |
|---|---|
| macOS MAX_INPUT collision | Renamed constant; simulated macro collision in portable regression target. |
| Apple libc++ finite subnormals | C-locale parser fallback handles finite subnormals; forced fallback tested on Linux. Actual macOS validation pending. |
| Embed repeatedly verifies and decodes | Immutable prepared module retained at load, independent VM state per invocation; existing C ABI preserved. |
| Record representation | Immutable typed fields: Int, Bool, Float, String and nested records; maximum 32 fields, depth 16. |
| Enum payloads | Optional typed payload and exhaustive matching in source. |
| Result / exception handling | Scalar typed Result, exhaustive matching, and early-return ? propagation in supported bindings; checked runtime traps are not catchable. |
| Map / Set | Specific domain diagnostics for malformed pairs, duplicate keys/items and size violations. Still bounded linear-scan integer collections (256 entries/items), not general generic maps. |
| Generic specialization | Int, Bool, Float, String; no general polymorphic type system. |
| Parallel squares | Small work stays serial; common helper shared by VM/AOT. Threshold already existed in v0.8 shared runtime. |
| Large list literals | Compiler emits chunked LIST and LISTFLAT; aggregate budget remains enforced. Older VBC2 readers cannot load the new opcode. |
| Static VM verification | Analyzes CFG stack/local types and definite assignment before execution; dynamic type and resource checks retained. |
| Mutex during gzip decompression | Bounded concurrent misses outside cache mutex, per-page coordination and invalidation epoch. Cache capacity retained. |

Additional runtime hardening: POSIX isolated-process execution can set CPU, wall clock, address-space, file-size and descriptor limits, strip inherited environment and use private working directory. This is not a filesystem/network sandbox; enforce external OS policies and container controls. Malformed bytecode mutation smoke testing adds limited deterministic negative coverage, not a substitute for continuous fuzzing or an independent audit.

## Performance
See benchmarks/prepared-embed-results.json and benchmarks/v10-paged-misses-results.txt. These are targeted microbenchmarks with matching checksums, not a general comparison against C++, Rust, or Java. The page benchmark uses four threads, 400 reads, 16 compressed pages, no retained cache and a median of 11 measured trials. Retained cache accounting excludes returned views and compression workspaces; there are at most four concurrent inflations per state. An uncached page may be inflated again by a waiter.

## 1.0 GA release gates
- Native macOS arm64/x86-64 and cross-platform CI; Linux tests alone do not prove portability.
- Expand arbitrary nominal types, generic maps/sets, exception handling semantics, modules, closures, and host capability bindings.
- Independent security review, continuous fuzzing and stronger OS resource and capability isolation.
- Performance acceptance on representative application workloads (latency percentiles, throughput, peak RSS, allocations), cross-language comparisons with equivalent algorithms and bounds.
- Driver-specific database integration testing, dependency CVE scanning, controlled patch validation, signed release provenance and rollback. Existing SBOM tooling does not imply live CVE detection or automatic safe deployment.

## Verification in this build
151 Python and cross-engine tests passed with no skips; 15 native test executables plus C11 ABI tests passed. The additional portability target simulates the renamed macOS macro and forces the C-locale floating parser on Linux. An 8,193-element list literal was compiled to VBC and executed successfully. See V10-VERIFICATION.txt.
