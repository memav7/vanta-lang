# Native parity and language P0 continuation — 2026-12-28

Resumed `052d982` on `dev/p0-integration`. This is a development checkpoint,
not a GA or assertion of complete P0 closure.

| Area | New in this build | Remaining |
|---|---|---|
| Register interpreter | All 51 fixed NativeSpec functions, including byte encodings and opaque Bytes, packed/paged data, SIMD, gzip/zstd, and bounded parallelSquares | Guest async opcodes, external list/opaque ABI, unified resource accounting |
| LLVM | Immutable internal records and compiler-lowered first-class closures, generic enums, sorted collections, trusted UTF-8 strings with code-point length, concat, comparisons and deep equality | External opaque/text ABI, tainted data, packed/paged/crypto capabilities, cancellation/async, unified resource accounting |
| Concurrency | Named linear spawn plus explicit sibling await; parent locals persist; ownership and frame scope enforced over verified ASYNCBEGIN/ASYNCEND | Transferable futures, multiple simultaneous handles per frame, arbitrary continuation suspension, brokered I/O await and register/LLVM coverage |
| Generics | One to four named type parameters, field-based structural domains, finite union/intersection of constraints; all specializations independently checked | Open-world traits/method contracts, recursive generic expansion and fully general inference |
| Security | New task and structural-domain mutation seeds, sharded independent regression runner | Independent audit, sustained libFuzzer execution and successful cross-platform CI |
| Memory | Bounded register opaque data arenas and LLVM immutable record/string arena | Uniform cross-engine allocation model, arbitrary list fields/captures in records and comparable isolated workload qualification |

## Named, bounded task usage

```vanta
fn square(n:Int)->Int{return n*n;}
fn main(){
    spawn pending=square([1,2,3]);
    let parent=7;
    let results=await pending;
    print(parent);
    print(results);
}
```

The label is not a regular transferable value. Exactly one live task per frame,
a direct-sibling same-block join, mandatory matching label, immutable task
result, and fatal-error cancellation are enforced. The existing global four
worker/128 outstanding admission limit remains in force. No ambient I/O
authority was added; see [guest async](P0-GUEST-ASYNC.md).

## Structural generic constraint usage

```vanta
record Person{age:Int}
record Employee{name:String,age:Int}
constraint Aged=fields{age:Int};
constraint NumText=any(Numeric,Ordered);
constraint Number=all(NumText,Numeric);
fn age[Item:Aged](x:Item)->Int{return x.age;}
fn main(){print(age(Employee("name",42)));}
```

A structural constraint enumerates previously declared concrete records with
all required fields and exact types; it is not an open-world interface.
Domains contain 1–8 members. Composition accepts only previously declared
domains; any is a stable union and all is an intersection. Generic declarations
have up to four distinct uppercase-leading parameters, which cannot shadow
declared type or domain names. Parameter names cannot later become nominal
type names within the same module. The global 512-function, 160-nominal and
200,000-node specialization caps remain; every permitted combination is
validated even if unused. See unit tests for invalid domains/ambiguity.

See [register usage](P0-REGISTER-INTEGRATION.md) and
[LLVM records and closures](P0-LLVM-RECORDS.md), with
[LLVM collection ABI](P0-LLVM-COLLECTION-ABI.md) for trusted host integration.

## Matched data benchmark

Raw results: [p0-register-data-results.json](../benchmarks/p0-register-data-results.json).
2,048 signed integers, matched checksum 44,689,566; identical VBC and fuel limit.
Three independent Python processes per variant, one warmup and seven timed
calls each; compilation/startup excluded.

| Kernel | Stack VM median ms | Register VM median ms | Stack RSS KiB | Register RSS KiB |
|---|---:|---:|---:|---:|
| Packed vector sum of squares | 0.15589 | 0.05229 | 15,272 | 15,240 |
| Packed serialization + gzip round trip + sum | 0.21067 | 0.13731 | 15,360 | 15,364 |

Register was 2.98x and 1.53x faster respectively in these samples. RSS includes
Python and loaded libraries; allocation accounting differs. Measurements were
conducted on a shared Linux host during tests, not release-calibrated isolated
hardware. No general superiority to C++, Rust, Go or Java is established.

## Validation commands

```sh
make -j3 runtime embed native-tests portability-regression mutation-test runtime/build/test_embed
runtime/build/test_embed
python3 ci/test_shards.py --jobs 4
python3 benchmarks/p0_register_data.py
```

The optional sharded runner discovers every test module, starts bounded
independent subprocesses, terminates process trees on timeout, requires native
runtime artifacts, and fails if any module fails or lacks a valid summary.
Normal `make test` remains the canonical sequential command. Per-module logs
and summary JSON are in `runtime/build/test-shards/`.

Focused validation includes 8,202 register native differential checks, 18
register/embedding Python tests, 44 LLVM tests, 7 named-task tests, 3 new
structural-constraint parity tests plus 28 previous generic/closure/structured
tests. Native targets, C11 embedding, Linux portability checks and all 6,156
bounded mutation inputs passed. Independent external audit and actual
macOS/ARM64 CI were not performed.

## Final integrated evidence

The bounded sharded runner completed all 57 discovered modules (361 tests,
359 passed and two optional driver skips: DuckDB and pymongo) in 138.14s,
with zero failed modules. See [machine-readable validated summary](p0-next-validation.json).
The native build/test command above exited zero, including 8,202 register
checks, independent 20 verifier groups, 6,156 mutation inputs, async pool
stress, C11 embedding and Linux portability test binaries. Both the register
checks and mutation inputs passed targeted local ASan/UBSan (LeakSanitizer
disabled). No complete sequential `make test` was rerun after this sharded
run; modules were isolated into separate processes on the same checkout.
Prior TSan pool/task tests passed in the previous checkpoint; this build
does not change native scheduler code. A release still requires independent
cross-platform test results, sustained security testing and audit, complete
capability/limit parity, and controlled equivalent-policy benchmarks.
