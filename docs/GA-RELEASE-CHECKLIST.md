# Road to 1.0 GA

Public source availability is separate from GA readiness. The current artifact
is 1.0.0-rc6 (embedded safe-compute DSL), not a production security certification. See RC6-RELEASE.md and GA-PROMOTION.md. Public RC5 CI run 51455116760 had actual failures; final GA promotion is blocked until the replacement commit is verified.

| Gate | Current status | Acceptance evidence |
|---|---|---|
| Linux regression | RC5 public x86-64 and ARM64 passed; RC6 local evidence in RC6-VERIFICATION.txt | Repeat all suites from clean public RC6 checkout |
| macOS arm64 | RC5 runner cancelled | All tests and representative native AOT cases on RC6 |
| macOS x86-64 | RC5 failed SQLite and isolation tests; portability patches in RC6 | Reverify actual runner; no inferred pass |
| Optional BSON Int64 and DuckDB | RC5 CI installed PyMongo; RC6 adds optional DuckDB real integration | RC6 driver tests pass on CI |
| Security review | RC5 public ASan crash fixed locally; fortified GCC sanitizer checks pass with leak detection off | Public GCC/Clang full leak checks, libFuzzer campaign, independent security review |
| Isolation | Strict Linux seccomp and denial tests; explicit resource-only fallback for trusted non-Linux workloads | Independent review, cgroup/UID/namespaces deployment, platform denial tests |
| Bytecode compatibility | Historical RC2 golden files, current VBC3 and ABI migration tests pass | Final 1.0 scope/compatibility sign-off |
| Performance | RC5 benchmarks historical; RC6 now revalidates packed frame CRC with O(n) work | Controlled representative benchmark, including tail/RSS and Rust/C++/Java |
| General-purpose features | Bounded DSL only; other features not GA scope | Explicit supported scope and limitations |
| DB/network/streaming | Host APIs, leases, encrypted streams, quarantine, sealed registry, SQLite tests; live vendor integration incomplete | Validate vendor/version combinations, TLS, KMS, replay and backpressure |
| Supply chain | Detached manifest/signature verification, advisory freshness and source inventory; CI provenance job defined | Actual attested release, complete deployed inventory, locked dependencies and rollback runbook |
| Public release | Apache-2.0 selection approved | Public repository, coverage of usage patterns, release notes and security reporting |
| GA sign-off | Pending | Evidence and maintainer approval, no unresolved release blockers |

Avoid claiming general superiority over C++, Rust or Java, automated
zero-vulnerability deployments, or certified production isolation.
