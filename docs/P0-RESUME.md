# P0 continuation — 2026-12-28

> Historical checkpoint: see [native parity P0 status](P0-NEXT-CHECKPOINT.md) for subsequent capabilities and qualification.

Resumed the tested source checkpoint `c456fa3` on `dev/p0-integration`.
This development checkpoint does not establish complete P0 closure or GA.

| Area | New in this build | Still open |
|---|---|---|
| Structured async | Scoped parent continuation and immutable joined results; fixed native four-worker/128-outstanding scheduler; bounded Python scheduler, admission rejection, cancellation, verifier lifetime tracking | General transferable futures, arbitrary CFG suspension, async I/O and LLVM/register async parity |
| Register engine | UTF-8 String, opaque untrusted text, bounded output, immutable record primitives, compiler-lowered closures and structured values, sorting/search/top-k | Bytes, packed/paged/compression/SIMD, parallelSquares, async and exact cross-engine budget parity |
| LLVM | Chunked LISTFLAT, deep nested list equality/inequality, pointer-free C/Python collection boundary | Records/arbitrary closure values, strings/native capabilities, async, cancellation and platform qualification |
| Generics | Finite generic enums, constrained nominal specializations in domains, nested calls and result-context inference, bounded generated identifiers | Open-world traits/interfaces, generalized inference, recursive generic expansion, payload types beyond existing record-layout restrictions |
| Security | TSan gate and native scheduler stress tests, new enum and live-scope fuzz seeds | Independent audit, sustained libFuzzer execution and independently successful cross-platform CI |
| Memory | Bounded wire ABI, arena and expansion limits; register text/record arenas, scoped task resource partitions | Common memory-accounting model and matched isolated process footprint across all engines |
| Performance | Same-work scoped-overlap microbenchmark | Rust/Go measurements; equivalent enforced limits and isolated hardware baselines |

## Usage

```vanta
fn square(x:Int)->Int {return x*x;}
fn main(){
    var parent=0;
    async results=square([1,2,3]) {
        parent=7;
    }
    print(parent);
    print(results);
}
```

The scope starts independent pure Int-to-Int worker jobs, executes the parent
block, joins and then binds the immutable result. No result access inside the
scope and no escaping task handles. Queued work is bounded globally per
runtime process and fails closed when admission capacity is exhausted.

```vanta
record Person {age:Int}
constraint Data=[Int,Person];
enum Choice[T:Data,U] {Value(T), Error(U), Empty}
fn wrap[T:Data,U](x:T,y:U)->Choice[T,U] {
    return Choice[T,U].Value(x);
}
fn main(){
    let choice=wrap(Person(42),false);
    match choice{
        Choice[Person,Bool].Value(v){print(v.age);}
        Choice[Person,Bool].Error(e){print(e);}
        Choice[Person,Bool].Empty{print(0);}
    }
}
```

Domains can enumerate concrete generic records or enums and nested lists of
them. Argument inference uses known expression types and explicit expected
result types from typed bindings/returns; ambiguity requires explicit arguments.
All finite specializations are validated, including unused alternatives.
The ordinary checker still validates every transformed call and layout.
Long generated symbol names use deterministic SHA-256 fallback to remain
within the VBC 128-character identifier limit.

See [register engine usage](P0-REGISTER-INTEGRATION.md) and
[LLVM collection input/output ABI](P0-LLVM-COLLECTION-ABI.md) for host examples.
LLVM native artifacts remain trusted in-process code, not a sandbox.

## Measurements and focused evidence

[Async benchmark](../benchmarks/p0-async-scope-results.json), 4 worker loops +
1 parent loop of 20,000 iterations each, matching checksum 4,947,015 and
same 10M fuel limit:

| Execution | Median warm latency (ms) |
|---|---:|
| Immediate join then parent work | 28.372 |
| Scoped overlap | 19.109 |

1.48x speedup (32.6% lower median latency) on this shared Linux host during
regression activity. Nine interleaved warm embedding calls. No general
latency guarantee or cross-language superiority claim.

Focused validations: 3,932 register native differential checks; 8 register
integration and 9 existing embedding tests; 31 LLVM tests including 556
equality fuel-boundary comparisons; 3 new enum tests across AST/VM/AOT and
25 prior generics/closures/structured tests; local GCC TSan passed for worker
pool, task scope (15 checks) and native async scheduler stress.
The integrated native suite passed, including 5,130 deterministic mutation
inputs, C11 embedding and Linux portability regressions. Actual cross-platform
GitHub CI, TSan/ASan whole-system qualification and independent audit are not
claimed. Rust/Go toolchains and sustained libFuzzer remain unavailable locally.

## Final checkpoint qualification

The scoped async agent's 8 new tests and 5 previous immediate-async tests
passed, including the embedding live-stack lease test and strict sandbox smoke.
All 5,130 mutation inputs passed local ASan/UBSan; the 3,932 register checks also
passed ASan/UBSan. LeakSanitizer was disabled for these local runs. All three
local TSan targets (work pool, native task scope, and new async pool) passed.
The full integrated Python discovery was interrupted by a workspace restart
after more than 130 test entries had been observed with no failures at the
last check. No clean complete Python-suite result is claimed for this build.
All code and focused validations were retained in commits. A fresh integrated
test run on the exact final source is still required before release.
