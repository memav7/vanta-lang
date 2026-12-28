# LLVM collection entry ABI and chunked list literals

The trusted Linux x86-64 direct LLVM backend now accepts and returns nested
lists of supported primitive values (`Int`, finite `Float`, `Bool`, `Unit`
where accepted by the source checker). Internal list operations retain bounded
immutable arena storage. Deep list equality and inequality charge exact printable-tree fuel (cached
conformance cost) and compare elements in order with short circuiting.
Chunked `LISTFLAT` lowering preserves evaluation
order and charges the VM's extra chunk count plus merged item count.

## Python host usage

```python
from vanta.llvm_scalar import build_shared, Kernel

source = """
fn pick(rows:List[List[Int]], i:Int)->List[Int] {
    return rows[i];
}
fn main() {}
"""
build_shared(source, "pick", "/tmp/pick.so")
kernel = Kernel("/tmp/pick.so", 2)
assert kernel.invoke([[1,2], [], [3]], 0) == [1,2]
assert kernel.invoke([[1,2], [], [3]], 1) == []
```

Inputs are exact Python lists or tuples with scalar values matching the declared
signature; output lists are newly allocated Python lists. Callers must not
mutate inputs while encoding them. `steps` is the guest execution fuel;
`max_output_cells` (collection ABI only) bounds output wire expansion. The
scalar-only machine ABI and old scalar metadata IDs are unchanged.

## Native wire contract

An exported collection-signature function uses a separate entry symbol:

```c
int32_t vanta_collection(uint64_t fuel,
    const int64_t *input, uint64_t incells,
    int64_t *output, uint64_t outcapacity, uint64_t *outcells);
```

The native caller must provide valid, aligned, nonoverlapping readable/writable
buffers of the claimed sizes, and a writable count pointer. Null input is
allowed only when the input cell count is zero. This is a trusted in-process
native interface, not a memory-safe boundary against malicious C pointers or
untrusted shared objects.

The wire format is pointer-free, in host-endian 64-bit cells. Scalars consume
one cell (Float is binary64 bits; Bool must be canonical 0/1; Unit zero). Lists
are encoded as their nonnegative length followed by each element's encoding
recursively. Arguments concatenate in declared order; a result has one
encoding. No input tail is accepted. Existing metadata symbols
`vanta_scalar_arity`, `vanta_scalar_param_type`, `vanta_scalar_result_type`
remain available: type ID = scalar leaf ID + 4 * list depth. Depth is at most
16. The raw collection entry never returns a guest pointer or handle. Nonzero
status means no valid result; the output buffer may contain partial serialized
data, but output count is committed only on successful guest completion and
serialization (callers must ignore both on errors). Status 12 is a wire output
capacity error. Status 11 is a collection length error.

Each invocation has at most 1,048,576 input cells, 1,048,576 output cells
(caller may lower the capacity), 100,000 items per list, and a shared 8 MiB
guest/input arena. Decode checks lengths and canonical scalar bits before
guest execution; trailing input and truncated lists are errors. Encode bounds
recursive expansion even if internal lists repeat the same child. Allocation
and serialization work are bounded independently of guest fuel and are not
charged as VM guest operations. Cumulative arena bytes and wire limits are not
equivalent to the VM heap's accounting, nor do they bound total process RSS.
The supported function instruction cap remains 4,096 and live local operand
peak 256.

## Evidence

Focused tests cover raw malformed inputs (negative/oversized counts, truncation,
trailing cells, noncanonical Bool, NaN/Inf), output capacity, arena exhaustion,
zero-argument list results, 100,000-item input, Float signed zero, nested
collections, trapping and repeated invocation cleanup, and exact VM fuel
boundaries for a nested chunked literal and deep equality. No arbitrary record/closure ABI,
string/opaque host values, cancellation, general native VM parity or new platform
qualification is claimed.

```sh
python3 -m unittest discover -s tests -p 'test_p0_llvm_*.py' -v
```
