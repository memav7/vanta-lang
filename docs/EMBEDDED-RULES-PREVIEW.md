# Embedded Rules Engine — developer trial

## Milestone and freeze

One use: operator-authored bounded rules in an existing backend. One engine:
verified native stack VVM. This is a developer preview checkpoint, not a new
language or package release. No compiler, engine, opcode or ABI feature expansion
unless a security/correctness problem or a demonstrated adoption blocker requires
it. Register VM, LLVM, general async, new syntax and advanced generics are parked.

## Trial instructions (30 minutes)

1. On a clean Linux x86-64 host, install Python 3.11+, Make, C++17 and zlib and
   libzstd development headers. Record OS, toolchain and prerequisite time.
   On Debian/Ubuntu, suitable native build packages are `build-essential`,
   `zlib1g-dev` and `libzstd-dev`; obtain Python 3.11+ separately if necessary.
2. From the source checkout, run `make embed` and `python3 -m examples.rules_preview`.
   Record time until the first result. Expected: READY_FOR_REVIEW,
   MISSING_INFORMATION, MANUAL_REVIEW. Do not skip native build errors.
3. Change only the synthetic rule to route discrepancies before missing information.
   Add a test for both flags together, then rerun `make rules-preview-test`.
   Restore the example after the experiment.
4. Import `ReviewPolicy` in a tiny host script. Use synthetic input only. Try a
   missing flag and observe the validation exception; ensure your host does not
   catch it and treat it as a successful policy result.
5. Describe one existing mechanism (CEL, Lua, WASM, hand-written code or other)
   and whether the new approach would replace it. Record which feature, tooling
   or trust issue would prevent adoption.

The example exposes three booleans and returns a checked routing code. It is not
an actual credit decision. The host controls rule selection, source identity,
entrypoint allowlist, PII minimization, deployment and review. The sample source
hash helps identify a policy revision but is not an approval or signature. Real
rule systems need authenticated artifacts and independent policy governance.

## Trial scorecard (one row per independent developer)

| Developer | Environment | Prerequisite minutes | First result minutes | Integration minutes | First blocker | Existing alternative | Would use? |
| --- | --- | ---: | ---: | ---: | --- | --- | --- |
| 1 | | | | | | | |
| 2 | | | | | | | |
| 3 | | | | | | | |
| 4 | | | | | | | |
| 5 | | | | | | | |

Measure both prerequisite-inclusive and after-prerequisite times. Aim for a first
result in five minutes after prerequisites, first integration within 30 minutes,
and at least two credible use cases preferring Vanta after five independent trials.
These are targets, not observed metrics. Do not collect customer data or sensitive
policy details. Do not compensate for setup failures by guiding the developer
through every step; record the trouble before helping.

## Host failure contract

Invalid host input, compiler/verifier errors, engine traps, time/fuel exhaustion,
unexpected return types/codes or nonempty output yield no routing result. The
sample deliberately propagates errors; the embedding application must quarantine
or retry through a controlled path, not automatically approve or decline anything.
The VM's cooperative timeout and logical budgets do not replace external isolation
and hard process-level limits. See the README and [ABI notes](EMBEDDING.md).

## Exit decision

Continue only if independent developers demonstrate demand, and prioritize their
observed blockers. If established alternatives perform better for the use case,
stop expanding features, revise positioning or retire the experiment. Production
and GA security and portability gates remain in force; do not conflate this trial
with a production release.

## Local checkpoint validation (2026-12-28)

Base `011136b`, preview branch `dev/embedded-rules-preview`. Built the native
embedding shared library and C11 test from source on Linux x86-64 (GCC 14.2.0,
Python 3.12.16). `make rules-preview-test` completed with all eight preview tests,
nine existing embedding tests and the native C11 ABI test passing; the demo
printed the three expected routes. No compiler, VM, AOT, LLVM or ABI implementation
was changed. The previous core checkpoint retains its separate 361-test evidence;
a full suite and new independent platform/sanitizer qualification were not
rerun for this documentation/example-only milestone. No outside developer trials
or competitive results have been recorded yet.
