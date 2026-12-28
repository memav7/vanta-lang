# Vanta Developer Preview — Embedded Rules Engine

Vanta is an experimental, statically typed language for **embedding bounded,
operator-authored business rules in an existing application**. Compile a rule
once, load it into the native stack VM, and call it repeatedly with typed inputs.
The application owns the data, policy deployment and final business decision.

This preview is for backend developers who want to explore versioned rules for
eligibility, fraud-review routing or validation without giving guest code
ambient access to application databases, files or networks. It is not a
standalone rule-management service, a Java replacement, or a production sandbox.

## Try it: a synthetic application-review rule

Prerequisites: Python 3.11+, GNU Make, a C++17 compiler and zlib/libzstd
headers and libraries. Linux x86-64 is the tested setup; macOS/ARM remains
unqualified. From the repository root (no Python package install is needed):

```sh
make embed
python3 -m examples.rules_preview
```

Expected routing results (not credit approvals):

```text
READY_FOR_REVIEW
MISSING_INFORMATION
MANUAL_REVIEW
```

The rule is written in Vanta ([full source](examples/rules_preview.vanta)):

```vanta
fn reviewRoute(documentsComplete: Bool, verificationComplete: Bool,
               hasDiscrepancy: Bool) -> Int {
    if !documentsComplete || !verificationComplete { return 1; }
    if hasDiscrepancy { return 2; }
    return 0;
}
fn main() {}
```

Embed an approved local rule in Python using the existing native ABI:

```python
from examples.rules_preview import ReviewPolicy, ReviewInput

with ReviewPolicy() as policy:
    result = policy.evaluate(ReviewInput(True, True, False))
    print(result.route)  # READY_FOR_REVIEW
    print(result.policy_sha256)  # source digest for the host audit trail
```

The example uses the stack VM explicitly, reuses a verified program, accepts
three strict booleans, sets per-invocation fuel/allocation/output budgets and a
cooperative deadline, and rejects unexpected return values/output. Failures
raise an exception: the host must stop automated processing and handle them
separately; it must not treat an engine error as a policy result.

## Why try Vanta instead of an existing engine?

| Alternative | Where it may be a better fit | What to test in Vanta |
| --- | --- | --- |
| CEL | Mature expression-oriented predicates in a host-controlled environment | Whether typed multi-step functions make more complex rules easier to maintain |
| Lua | Established lightweight scripting and mature embedding ecosystem | Whether explicit static types and built-in execution budgets fit your rules better |
| WebAssembly | Portable compiled modules and existing runtime/tooling ecosystem | Whether a small source-to-VM workflow is simpler for operator-authored policies |

These are hypotheses for developer trials, not evidence of superior safety,
performance, adoption, or feature coverage. Use established alternatives if
they already meet your requirements.

## Safety and preview scope

- **Trusted operator-authored source only.** Do not compile untrusted source or
  accept arbitrary uploaded bytecode in an application process. The independent
  VM verifier is a defense layer, not a security certification.
- No ambient network, file or database operations through this embedding ABI.
  The host owns input validation, authorization, secrets, output handling and
  provenance. A source digest identifies bytes but does not authenticate them.
- Per-call fuel, allocation and output limits are logical VM budgets, not hard
  process RSS bounds. The cooperative deadline is not an external watchdog.
  Native bugs, compiler costs, startup and dependency memory are not contained
  by these limits. Use independent OS/process isolation and external resource
  limits for adversarial workloads; this preview is not qualified for them.
- No production lending logic is included. Synthetic review routes are not
  underwriting, approvals or regulated decisions. Never use real customer
  data in trial feedback; actual policy needs review and governance.
- Only the native **stack VM** is supported by this preview. Register VM, LLVM,
  AOT and extra language features are frozen, not removed; no changes to language
  semantics or package version are implied by this milestone.

## Join the developer trial

Run `make rules-preview-test` for the focused preview and ABI regression tests.
Follow the [trial guide](docs/EMBEDDED-RULES-PREVIEW.md) and share the first
blocker, elapsed time, and whether you would replace an existing rule mechanism.

[Native embedding ABI](docs/EMBEDDING.md) · [Security policy](SECURITY.md) ·
[Development history](docs/DEVELOPMENT-HISTORY.md) ·
[Latest core checkpoint](docs/P0-NEXT-CHECKPOINT.md) · [License](LICENSE)

**Status:** developer preview milestone, not GA, independently audited software,
or a published package release. Existing version metadata remains unchanged.
