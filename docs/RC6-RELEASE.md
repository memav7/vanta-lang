# 1.0.0-rc6 — GA hardening candidate

RC5 public CI confirmed Linux x86-64 and ARM64 but found an AddressSanitizer crash in AVX-512 reduction and macOS Intel SQLite and isolation errors. The macOS ARM64 run was cancelled. A final GA tag is not issued yet.

- Register-only AVX2/AVX-512 reductions, unaligned vector loads/stores, stronger packed byte-buffer validation and locale-independent verifier parsing. Serialization now revalidates frame checksums in O(n) time without copying, with proportional VM fuel accounting.
- Strict Linux subprocess VM with a default-deny thread-synchronized seccomp policy and native denial tests. See GA-ISOLATION.md for supported platforms and limitations.
- Sealed database capabilities, SQLite write authorization, deadline rollback, portability for Python builds omitting the extension API. DuckDB optional integration test added to CI.
- Historical VBC2 artifacts and ABI compatibility tests; proposed 1.0 compatibility policy.
- Detached release manifests, signature/version/commit verification, advisory freshness, wheel inspection and source inventory hardening. No production signing root bundled.
- Four-platform CI, GCC/Clang sanitizer jobs, verifier fuzzing and exact-commit source archive attestation. No automatic GA publication.

Vanta remains a bounded embedded compute DSL. General-purpose I/O, unrestricted FFI, arbitrary generics, language-wide performance superiority, universal live database support and certification are not claimed. See GA-PROMOTION.md and GA-RELEASE-CHECKLIST.md.
