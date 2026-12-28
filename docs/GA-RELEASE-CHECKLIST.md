# Road to 1.0 GA

Public source availability is separate from GA readiness. The current artifact
is the 1.0.0 version promotion build for a bounded embedded compute DSL, not a production security certification. RC6 commit `7895363449afb5bcba4eb3d0c4e08d10a933c06c` passed every job in GitHub Actions run 51519713525 (https://github.com/memav7/vanta-lang/actions/runs/51519713525). The new 1.0.0 commit requires its own public CI and final sign-off before tagging. See RELEASE-1.0.0.md and GA-PROMOTION.md.

| Gate | Current status | Acceptance evidence |
|---|---|---|
| Linux regression | RC6 public x86-64 and ARM64: all 201 Python tests and native/portability suites passed | Reverify exact 1.0.0 commit |
| macOS arm64 | RC6 public: all 201 Python tests and native/portability suites passed | Reverify exact 1.0.0 commit |
| macOS x86-64 | RC6 public: all 201 Python tests and native/portability suites passed | Reverify exact 1.0.0 commit |
| Optional BSON Int64 and DuckDB | RC6 CI ran both driver tests without skips across all four runners | Reverify exact 1.0.0 commit; live remote vendor tests separate |
| Security review | RC6 GCC/Clang sanitizer jobs passed; 100,000 libFuzzer iterations completed | Reverify exact 1.0.0 commit; independent security review remains pending |
| Isolation | RC6 strict Linux seccomp denial tests passed on x64 and ARM64; macOS strict fails closed and trusted fallback tested | Independent review and operational cgroup/UID/namespaces deployment |
| Bytecode compatibility | Historical RC2 golden files, current VBC3 and ABI migration tests pass | Final 1.0 scope/compatibility sign-off |
| Performance | RC5 benchmarks historical; RC6 now revalidates packed frame CRC with O(n) work | Controlled representative benchmark, including tail/RSS and Rust/C++/Java |
| General-purpose features | Bounded DSL only; other features not GA scope | Explicit supported scope and limitations |
| DB/network/streaming | Host APIs, leases, encrypted streams, quarantine, sealed registry, SQLite tests; live vendor integration incomplete | Validate vendor/version combinations, TLS, KMS, replay and backpressure |
| Supply chain | RC6 detached manifest/signature verification, advisory freshness, source inventory and source provenance job passed | Attest exact 1.0.0 package; production trust roots, complete deployed inventory, locked dependencies and rollback runbook |
| Public release | Apache-2.0 selection approved | Public repository, coverage of usage patterns, release notes and security reporting |
| Developer documentation | Language guide (LANGUAGE.md) with documented 1.0 limitations; nine-step tour with golden outputs checked on interpreter, VM, AOT and Python embedding (tests/test_tour_examples.py) | Review by a developer outside the project; confirm the limitations list is acceptable for 1.0 |
| Developer preview | `ci/devpreview.sh` builds a self-contained bundle per platform, extracts it and runs a 26-check self-test; CI `dev-preview` job uploads one per runner | Collect preview feedback; signed binary artifacts before GA (bundle checksums are currently unsigned) |
| Language usability | Fixed before GA: core conversions `intToString`/`floatToString`/`boolToString`, floor `intDiv` and `truncate`/`floor`/`ceil`/`roundToInt` on all engines (tests/test_core_conversions.py: about 2,200 randomized and edge cases against Python reference arithmetic, identical faults, C ABI). `sortedMap`/`sortedSet` still require pre-sorted keys (documented) | Reverify exact commit on all CI runners and sanitizers; maintainer sign-off on the new reserved names |
| GA sign-off | Pending | Evidence and maintainer approval, no unresolved release blockers |

Avoid claiming general superiority over C++, Rust or Java, automated
zero-vulnerability deployments, or certified production isolation.
