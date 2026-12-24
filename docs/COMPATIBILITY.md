# Compatibility policy for the 1.0 line

**1.0 stable API scope (promotion build):** the VBC3 verified VM and C scalar embedding ABI v1. The Vanta source language is a bounded embedded computation DSL; AST and trusted AOT are additional engines. General application I/O, unrestricted FFI, exception unwinding, arbitrary generics, and a JVM-style application ecosystem are not part of the supported contract.

- The 1.0 compiler emits VBC3. The 1.0 runtime reads VBC3 and the RC2-era VBC2 dialect, rejecting unknown versions. Old runtimes cannot necessarily run newer compiler output; upgrade the runtime first. Verification and tightened resource/security checks may reject unsafe artifacts that older versions accepted.
- `runtime/embed.h` defines the scalar C ABI. Consumers must check the ABI version, initialize limits with the public initializer, and keep handles alive according to the ownership contract. Additive functions do not require struct layout changes. A future incompatible ABI requires a new major ABI version.
- The current wire formats VPK1 and VCL1 remain versioned. Bounds, checksum and authentication checks are not bypassed for legacy data. Bytecode headers and checksums are not signatures.
- The security-first default permits stricter validation in patch releases. Do not depend on exact diagnostic wording, internal generated identifiers, disassembly, timings, allocator behavior or the ordering of implementation internals.
- Golden historical fixtures under `tests/fixtures/rc2/` exercise VM and embedding compatibility with actual RC2 artifacts. New compatible additions must preserve these fixtures and pass the differential, native and portability suites.

This policy is scoped to the documented DSL APIs. It does not assert arbitrary source compatibility or guarantee that a workload completes within the same resource budget as an older build. Pin the compiler/runtime pair in production and revalidate representative workloads on upgrade.
