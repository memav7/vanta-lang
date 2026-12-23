# Road to 1.0 GA

Public source availability is separate from GA readiness. The current artifact
is 1.0.0-rc5 (embedded safe-compute DSL), not a production security certification. See RC3-LANGUAGE-RUNTIME.md, RC4-HOST-SECURITY.md and RC5-PERFORMANCE.md for the candidate changes.

| Gate | Current status | Acceptance evidence |
|---|---|---|
| Linux regression | Integrated RC5: 182 passed, 1 optional skip; 16 native suites and portability passed | Repeat from clean public checkout |
| macOS arm64 | Pending actual execution | All tests and representative native AOT cases |
| macOS x86-64 / Linux arm64 | Pending actual execution | Same tests, compiler and native dependency versions |
| Optional BSON Int64 | Pending real driver dependency | CI with PyMongo installed and passing regression |
| Security review | Local ASan/UBSan verifier, execution and arena suites pass with leak checks disabled (container limitation); libFuzzer and independent review pending | Threat model, audit findings remediated; fuzzing coverage, full leak checks and sanitizers |
| Isolation | Resource-limited POSIX launcher present; incomplete network/filesystem sandbox | Enforced deployment policy, denial tests and operational runbook |
| Bytecode compatibility | Compiler emits VBC3; runtime accepts VBC2 and VBC3; timed embedding API additive | Published stable policy and migration test matrix |
| Performance | RC5 VPK1 encoder benchmark and repeatable comparison harness; tail/RSS limits documented | Representative P50/P95/P99, throughput, peak RSS, fair Rust/C++/Java comparison on dedicated hardware |
| General-purpose features | Bounded DSL subset | Stable scope decision; document unsupported features rather than claim completeness |
| DB/network/streaming | Host APIs, optional provider adapters, RC4 leases, bounded encrypted streams and JSON/CSV quarantine; not full guest parity | Integration tests for supported provider/version combinations, TLS, KMS, replay policy and backpressure |
| Supply chain | Source inventory and signed-feed staging | Complete deployed artifact inventory, advisory freshness, locked dependencies, signed artifacts and rollback |
| Public release | Apache-2.0 selection approved | Public repository, coverage of usage patterns, release notes and security reporting |
| GA sign-off | Pending | Evidence and maintainer approval, no unresolved release blockers |

Avoid claiming general superiority over C++, Rust or Java, automated
zero-vulnerability deployments, or certified production isolation.
