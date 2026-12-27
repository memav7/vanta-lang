# Native scalar register-IR pilot

This independent runtime pilot lowers an independently verified VBC Program
into an internal scalar register instruction representation. It is not a
replacement of the default VM, not a new bytecode format, and not exposed in
the public CLI/embedding ABI yet.

Select an entry at preparation; the normal native verifier validates the
whole program (including unrelated and unreachable instruction syntax).
The pilot lowers only the entry's transitive user-defined call graph. Every
opcode in those functions must belong to the supported set, even when
unreachable. After preparation, no textual instruction operand or function
name is interpreted during guest execution.

For each reachable bytecode position, a bounded CFG walk derives its unique
incoming operand height. Local register numbers are fixed bytecode local
slots; operand register numbers are local-count plus logical operand
position. Each lowered operation encodes explicit source/destination slots,
branch or callee destination and immediate fields, with consistent fixed
register positions across CFG joins. Unreachable operations are marked
invalid. Invocation creates fixed scalar register files per frame; calls
synchronously borrow contiguous argument slots from the suspended caller.

* Int64 checked addition, subtraction, multiplication, floor-sign modulo and
  negation; Bool not, scalar equality/inequality, Int ordering; Unit.
* General scalar branches, loops, locals, duplicate, discard, return, direct
  calls including recursion; no requirement to match a superinstruction
  pattern.
* Original per-op fuel, call entry, argument/result scalar conformance,
  equality printable/comparison fuel, and global live operand/frame depth
  limits. Cooperative cancellation and deadline checks; a deadline is not a
  preemptive process isolation guarantee.
* Metadata and fixed register cells are charged to bounded cumulative
  invocation allocation budget. This is a **different storage policy** from
  the stack VM's lazy vector/local allocation. Exact allocation threshold
  parity and exact RSS accounting are *not* claimed. A much tighter
  allocation limit can reject a register invocation earlier or later than
  the stack VM; never silently switch execution modes under that limit.
* No Float/DIV, strings, lists, collections, native capabilities, I/O, guest
  exception handlers, or tainted/opaque values; those opcodes and non-scalar
  signatures in the selected graph fail preparation. Independently valid
  unsupported functions outside the selected graph cannot be invoked by
  this prepared pilot. No externally provided register IR is accepted.

Focused differential testing compares results and exact error outcomes against
the ordinary prepared VM through thousands of exact step-budget boundaries,
global live operand and recursive depth limits, scalar arithmetic overflow,
random operands, Bool and Unit, CFG joins and branch behavior. Rejections
cover unsupported operations/capabilities, mandatory verification, malformed
and unreachable source instructions, allocation and cancellation controls.

```sh
g++ -std=c++17 -O2 -Wall -Wextra -pthread -I runtime \
    runtime/test_register_vm.cpp runtime/verify.cpp runtime/execute.cpp \
    -lz -lzstd -o /tmp/test-register
/tmp/test-register
```

The full register-runtime P0 gate remains open: all remaining types and
operations, guest exceptions and native async, stable allocation and trap
ordering, full verifier/ownership and cancellation stress, integration into
the default native runtime and public interfaces, cross-platform tests,
fuzzing, and measured benefit across realistic workloads. Only the two matched scalar microbenchmarks below establish performance evidence. Its internal instructions retain logical before/after
height to enforce original live-stack restrictions even though operands no
longer use vector push/pop dispatch.

## Matched scalar benchmark

Run `python3 benchmarks/p0_register_scalar.py` to reproduce. Nine shuffled
warm C++ host invocations after three warmups, same checked bytecode, inputs,
fuel and checksum. Compilation and verification are excluded. GCC 14.2
`-O2`, shared Linux x86-64 host (other build jobs may contribute noise).

| Kernel, 100,000 iterations | Existing optimized stack VM | Register pilot | Speedup |
|---|---:|---:|---:|
| sumTo | 4.032 ms | 3.576 ms | 1.13x |
| callSum | 42.487 ms | 8.299 ms | 5.12x |

Raw results: [p0-register-scalar-results.json](../benchmarks/p0-register-scalar-results.json).
The register pilot has a different allocation policy, no Float/container
support and no default CLI/ABI selection. These two scalar timings do not
establish generalized register VM superiority or lower RSS.
