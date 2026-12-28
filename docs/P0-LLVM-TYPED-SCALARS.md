# Direct LLVM typed-scalar development checkpoint

> Historical checkpoint. See [P0 integration status](P0-INTEGRATION.md) for the latest capabilities and open gates.

The LLVM backend now lowers reachable typed scalar guest functions directly to
LLVM IR and Linux x86-64 machine code. The input is checked Vanta source (not
arbitrary LLVM IR or external VBC). A stack/local type and definite-assignment
fixed point over the scalar VBC control-flow graph handles lexical slot reuse
and enforces identical stack types at control-flow joins. The IR is verified
both before and after LLVM's O2 optimization passes; no C++ source generation
is used for the guest code.

## Supported

- Function parameters, results, and locals of `Int`, `Float`, `Bool`, and
  `Unit`; branch/loop control, short circuiting, direct calls to guest functions,
  and recursive calls with an explicit frame limit.
- Checked 64-bit signed add/subtract/multiply/negate.
- Python/Vanta-signed modulo, including the minimum Int modulo -1 special
  case, with a checked zero divisor.
- Int/Int division produces binary64 from exact quotient/remainder with
  ties-to-even, not from prematurely rounded Float operands.
- Mixed or Float arithmetic, with finite result checking and checked
  division by either sign of zero. Float negation preserves the zero sign.
- Exact Int/Float order/equality even around 2^53 and the signed Int bounds.
  Comparisons do not first round integers to Float.
- Restricted scalar ABI metadata and shared instruction fuel across all
  guest calls. A default maximum of 128 live guest frames and 4096 live
  operand cells across suspended callers is checked independently of LLVM
  optimization.

The kernel ABI retains the original Int-only machine signature:

```c
int32_t vanta_scalar(uint64_t fuel, int64_t *out, /* N int64_t cells */ ...);
int32_t vanta_scalar_arity(void);
int32_t vanta_scalar_param_type(int32_t index);
int32_t vanta_scalar_result_type(void);
```

The variadic notation above describes the signature family, not an actual
variadic ABI: callers must bind the exact fixed arity. Metadata uses Unit=0,
Int=1, Float=2, Bool=3, and -1 for invalid parameter index. Float cells contain
raw IEEE-754 binary64 bits, Bool=0/1, Unit=0. Noncanonical raw arguments and
null output pointers are rejected. The Python `Kernel` wrapper marshals the
exact types and validates them before the native call.

Statuses: 0 success, 1 Int overflow, 2 fuel exhausted, 3 invalid input,
4 division by zero, 5 nonfinite Float result, 6 call depth exceeded,
7 live operand stack exceeded. Failure does not publish a result.
Existing all-Int pilot libraries lacking type metadata remain usable.

## Usage

```sh
python3 -m vanta llvm-aot examples/p0_llvm_numeric.vanta --function floatFold -o /tmp/fold.so --emit-optimized-ir /tmp/fold.ll
python3 -c 'from vanta.llvm_scalar import Kernel; k=Kernel("/tmp/fold.so",1); print(k.parameter_types,k.result_type,k.invoke(100))'
```

Requires a trusted LLVM shared library and C linker. Tested with Linux x86-64
LLVM 19.1 and a smoke compile/run with LLVM 17. Use a fresh output path for each
loaded artifact: operating system dynamic loaders may retain a prior loaded
library for a reused pathname.

## Validation

```sh
make embed
python3 -m unittest discover -s tests -p test_p0_llvm_scalar.py -v
python3 benchmarks/p0_llvm_numeric.py
```

12 focused tests passed on Linux x86-64, including exact success/failure fuel
boundaries across calls, signed modulo, 1,072 Int-division edge/seeded-random
differential cases, exact mixed comparisons, Float signed-zero bits, overflow,
nonfinite results, recursion depth, and shared operand stack exhaustion.

[Matched numeric measurements](../benchmarks/p0-llvm-numeric-results.json):
100,000 loop iterations, nine interleaved warm invocations, identical results
including bitwise Float agreement. Median milliseconds:

| Workload | VVM | LLVM O2 | GCC 14.2 C++ -O2 |
|---|---:|---:|---:|
| callSum (checked Int calls/modulo) | 36.946 | 0.219 | 0.125 |
| floatFold (Float + exact Int division) | 42.419 | 0.989 | 0.974 |

LLVM is ~168.5x and ~42.9x faster than VVM in these cases, respectively. It is
slower than the C++ reference on the Int case and near parity on the Float
case. The C++ reference checks arithmetic but has no fuel or guest stack
accounting; all three exclude compilation; shared-host noise and different
Python host wrappers apply. Rust was not measured because rustc was unavailable.
These are microbenchmarks, not language-wide rankings.

## Limits and open gates

Compiler caps: 262,144 source bytes, 64 reachable functions, 16,384 total
reachable-function instructions (maximum 4,096 per function), 256 local slots
per function, 256 operand cells per frame, 16 parameters per function; bounded
type-analysis visits. The native library supports a fixed 1..100,000,000 fuel
range, default VM-equivalent depth and live operand stack limits, and valid
scalar inputs. Other VM allocator/output limits, dynamic timeout/cancel,
custom frame/stack limits, guest I/O and ambient capabilities are not offered.
The VM's cumulative logical allocation charges are not mirrored: scalar
native compilation uses fixed native frame storage. The host must provide an
ordinary sufficient native thread stack and default IEEE-754 FP environment.

Collections, first-class runtime closures, native capabilities, async,
exception handler operations, and arbitrary LLVM/VBC input are unsupported
and rejected on reachable code. This is a scalar CFG typing pass, not a single
shared register IR spanning every language engine. Linux x86-64 only; no
macOS/ARM or untrusted guest isolation claim. Native generated code is trusted
by the host; use separate process controls for untrusted workloads. The LLVM
library, linker, generated artifact paths and host must all be trusted.
