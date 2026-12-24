# Native-core development: lexical slot allocation

The bytecode compiler now uses the peak number of simultaneously in-scope
bindings instead of the total number of declarations. It reuses slots only
after a lexical scope ends. Function parameters and still-live outer bindings
remain pinned; for-loop collection snapshots, counters and current items remain
allocated through the loop backedge. A fresh binding always stores before it
loads. No closure or local reference can escape in the current source language.

The serialized VBC 3 format and independent verifier are unchanged. Existing
VBC 2/3 artifacts remain executable. Instructions and their order are retained,
except for physical local indices and the function frame-size header. This
improves the verifier's state footprint and the runtime's logical allocation
budget without eliminating any check. It is not a general dataflow register
allocator; a value may remain resident until overwritten or the frame returns.
Future escaping closures will require a separately designed capture model.

## Benchmark

On Linux x86-64, using the exact same pre-change native embedding library for
both artifacts, 240 disjoint scopes, nine alternating rounds, 100 invocations
per round. Results in `benchmarks/native-core-slot-results.json`:

| Metric | Baseline | Candidate |
|---|---:|---:|
| Frame slots | 241 | 2 |
| Bytecode bytes | 15,007 | 14,261 |
| Minimum accepted logical allocation budget | 54,367 B | 46,719 B |
| Median native prepare/load | 2.201 ms | 1.003 ms |
| Median hot invoke through Python C ABI | 56.953 µs | 54.806 µs |

The slot count is not a process RSS measurement. The budget floor includes
other VM charges. Shared host timings are directional (about 2.20x prepare,
1.04x hot invocation). No hardware-specific optimization or C++/Rust
superiority is claimed here.

Reproduce using a trusted local baseline Git revision and a native library
built from that revision:

```sh
python3 -m benchmarks.native_core_slots \
  --baseline-ref 491f80b6d6d7dbd816d4a6b1190aecb5b21777f7 \
  --library /path/to/baseline/libvanta_embed.so
```
