# P0 integration checkpoint — 2026-12-28

> Historical checkpoint: see [P0 continuation status](P0-RESUME.md) for newer capabilities and validation.

Development branch `dev/p0-integration`, based on `c259505`. This is not a GA tag.
Supersedes the status tables in earlier P0 checkpoint documents.

| Gate | New implementation | Remaining before closure |
|---|---|---|
| Guest concurrency | [Bounded async fanout/join](P0-GUEST-ASYNC.md), AST/stack VM/C++ AOT, ordered results, 32 jobs/4 workers, partitioned budgets, pure worker verification | General resumable continuations/futures, I/O await, register/LLVM async, global admission/cancel parity |
| Register runtime | [Explicit CLI/C/Python pinned engine](P0-REGISTER-INTEGRATION.md), cached verified IR, Float, typed Int exceptions, bounded nested primitive lists | String/taint/Bytes/records/native capabilities/PRINT/async; exact cross-engine memory/limits parity; no default switch |
| LLVM compiler | Typed Int exceptions and finally, internal scalar/nested list parameters and returns, bounded immutable arena, static scalar closure specialization | External collection ABI, arbitrary first-class closures/records, LISTFLAT, cancellation, resource accounting and other runtime operations |
| Generics | Finite named domains with nominal/list members, generic records, nested type arguments, unique argument inference | General traits/interfaces, open-ended or recursive specialization, generic enum and arbitrary type inference |
| Memory | Register bounded immutable list arena, LLVM checked 8 MiB invocation arena with cleanup, per-task deterministic allocations | Consistent logical accounting and RSS measurements across all engines; list fields and captures in arbitrary records |
| Security | Bounded execution mutation harness, 4,104 deterministic mutation inputs, CI libFuzzer execution and expanded sanitizer targets, 4,104 inputs passed ASan/UBSan (local LeakSanitizer disabled) | Independent audit, actual sustained libFuzzer/sanitizers and cross-platform CI runs; no assertion of complete coverage |
| Performance | Matched checked numeric workloads with Java reference added | Rust/Go execution, comparable process RSS, equivalent limits and repeated isolated baseline qualification |
| Portability | Linux regression target | Independently successful macOS and ARM64 CI, other platform ABI qualification |

## Nominal generics

```vanta
record Person { age:Int }
constraint Data = [Int,Person];
constraint Rows = [List[Person],List[List[Int]]];
record Box[T:Data] { value:T }
record Envelope[T:Data] { box:Box[T] }
fn unbox[T:Data](b:Box[T])->T { return b.value; }
fn identity[T:Rows](x:T)->T { return x; }
fn main(){
    let x=Box[Person](Person(42));
    print(unbox(x).age);
    print(identity[List[List[Int]]]([[5]])[0][0]);
}
```

Named domains must be declared before use; members are unique and bounded to
eight scalar or previously declared nominal types (or lists of those).
Templates take one or two type parameters (T/U). Every finite specialization
is checked, even if unused; compilation caps specialization functions, records,
nodes and inference candidate checks. Argument inference uses known literal,
local, declared function result, constructor and homogeneous nonempty list
types; conflicting or ambiguous candidates need explicit arguments. The
ordinary nominal type checker independently validates the resulting code.
Generic records still obey the existing record layout restrictions, including
acyclicity and allowed field types. No implicit runtime type erasure or
unbounded type expansion is introduced at the source level.

## Cross-language numeric comparison

Raw results: [p0-cross-language-results.json](../benchmarks/p0-cross-language-results.json).
Two checksum-verified 100,000-iteration warm kernels, milliseconds (median of 9):

| Kernel | VVM | Direct LLVM | C++ O2 | Java 21 |
|---|---:|---:|---:|---:|
| callSum | 60.662 | 0.471 | 0.198 | 0.351 |
| floatFold | 48.155 | 1.160 | 1.049 | 0.387 |

Compilation and startup excluded; Java timed inside a separately warmed JVM;
other engines use Python host wrappers. Java/C++ check arithmetic but do not
enforce guest fuel and resource constraints. These shared-host numbers do not
establish general performance superiority; LLVM is slower than C++ and Java
for these samples. Rust compiler and actual Go compiler are unavailable.
A separate process-isolated internal nested-list benchmark (4,000 iterations,
same checksum and fuel cap) provides initial RSS and latency measurements:
[raw samples](../benchmarks/p0-list-memory-results.json).

| Engine | Median process peak RSS (KiB) | Median warm latency (ms) |
|---|---:|---:|
| Stack VM | 15,672 | 7.553 |
| Register VM | 16,392 | 3.052 |
| Direct LLVM | 14,604 | 0.030 |

Each engine ran in three separate Python processes, using precompiled artifacts
(one warmup plus five timed calls per process). Peak RSS includes the Python
host and loaded libraries, not just guest list memory. LLVM optimization can
eliminate work; allocation budgets differ. These shared-host measurements
overlapped other regression tests; repeat on an isolated machine for release
qualification. Register is faster for this workload but uses more process RSS
than the stack VM; no generalized claim is made.

## Reproduction

```sh
make -j2 test portability-regression
make mutation-test
python3 benchmarks/p0_numeric_cross_language.py
python3 benchmarks/p0_list_memory.py
bash ci/sanitize.sh
bash ci/fuzz.sh   # requires clang/libFuzzer
```

The acceptance gates are not all closed; do not publish a GA or release tag on
this branch. Previous public repository publication was not established from
this workspace.

## Integrated validation evidence

Linux x86-64, GCC 14.2, LLVM 19, Java 21. `make -j2 test portability-regression`
ran all 19 native targets (including mutation), C11 embedding and portable
float/verifier checks successfully. Python discovery ran 318 tests in 297.938
seconds: two optional driver skips (DuckDB, pymongo) and three failed subtest
assertions across two test methods, all requiring newly valid implicit generic
calls to fail under the historical explicit-only syntax. Those assertions
were replaced with ambiguous-call rejection, and positive inferred scalar
and nominal cases were added. The affected legacy suites (4 + 8 tests) and
new nominal generic suite (3 tests) then passed in full. Implementation code
was unchanged during that test correction. Thus 316 tests are covered by
successful results across the integrated and targeted reruns, plus two
optional skips; a clean single full-suite run of the exact final tree is
still required for release qualification.

Focused evidence: register native differential 3,020 checks; register CLI/ABI
6 tests; existing embedding 9; LLVM 25 tests (278 collection/exception
fuel-boundary comparisons); async 5 tests, including hostile bytecode and
timeout checks; 4,104 mutation inputs under both normal runtime and local
ASan/UBSan with LeakSanitizer disabled. Sustained libFuzzer, TSan and independent
macOS/ARM64 runs were not performed. SBOM is source inventory, not verified
CVE clearance or a signed attestation.
