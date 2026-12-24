# Native-core VM call and local-frame allocation

Synchronous guest calls now borrow the argument tail of their caller's
operand vector until the callee returns. Native callbacks consume immutable
inputs during that call; guest callee locals move argument ownership. The
caller cannot reallocate its operand vector during the call. Small function
frames allocate four optional Value cells in the native stack frame;
larger frames still allocate a vector. The original operand vector is kept.
Logical allocation charges and step, live-stack, depth, output and cancellation
checks remain in effect. This reduces ordinary heap allocation traffic, not
necessarily RSS; inline cells increase fixed native-stack footprint.

## Matched measurements

Prepared VM, 100,000 iterations, nine interleaved trials on shared Linux host,
same GCC flags and bytecode. Ordinary C++ new counts are measured separately
from latency. All checksums matched.

| Case | Prior ms (wall median) | Hybrid ms | Speed ratio | Prior new calls | Hybrid new calls |
|---|---:|---:|---:|---:|---:|
| Small call | 69.443 | 57.627 | 1.21x | 400,004 | 200,003 |
| Eight-argument call | 130.730 | 107.330 | 1.22x | 400,006 | 300,005 |
| Scalar, no call | 32.048 | 38.702 | 0.83x | 4 | 3 |

Requested ordinary new bytes fell from 12,800,160 to 7,200,096 for small
calls and from 52,000,448 to 32,800,384 for wide calls. CPU timing and
wall timing agree directionally; substantial shared-host variability remains.
No process RSS, p99 latency, or general VM speedup is asserted. Scalar
regression remains a follow-up priority.

See `benchmarks/native-core-vm-results.json` and
`benchmarks/native_core_vm.cpp`, `benchmarks/native_core_vm.py`.
Earlier inline-operand-stack experiment results are explicitly archived in
`benchmarks/native-core-vm-inline-experiment-results.json`, not the selected
implementation; concurrent wall-only measurements of the selected variant
are in `benchmarks/native-core-vm-concurrent-wall-results.json`.

The 64-case execution suite includes zero-arity, recursion, wide argument
calls, string lifetime, operand-stack prefix handling, and exact logical
fuel and allocation thresholds.
