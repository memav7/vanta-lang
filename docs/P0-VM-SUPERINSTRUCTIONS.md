# P0 native VM: decoded local-register fast paths

This is an internal, guarded superinstruction optimization for the existing
verified stack-bytecode VM. It is not a new wire format, all-register VM, JIT,
or new guest capability. VBC/ABI, verification, and public APIs are unchanged.

On preparation, after verification, the VM recognizes four-instruction
sequences:
- `LOAD; (LOAD or PUSHI); (ADD/SUB/MUL); STORE`
- `LOAD; (LOAD or PUSHI); (LT/LE/GT/GE); (JF or JT)`

Only the first decoded opcode is marked, with the same size and operand
layout as before. All instruction offsets remain intact, and a branch into
the middle executes the original instructions. There is no way to declare a
superinstruction in supplied bytecode. This path uses initialized native local
cells directly when both operands are Int, the original stack already has
capacity for both temporaries, the total live-stack limit permits them, and
fuel covers the original sequence. No logical heap charges are avoided;
initial capacity growth always follows the original path. The total fuel
cost and checked overflow recurrence are unchanged. Mixed numeric types,
tight limits, and deadline/cancellation-controlled executions fall back to
the original operations. This deliberately preserves per-op cooperative
polling and trap order rather than introducing a new time budget contract.
Independent verifier/VM safety checks and the process sandbox remain needed.

## Measured workload

GCC 14.2.0, C++17, -O2 -pthread, identical native library and verifier source,
matched prepared programs, 100,000 loop iterations, nine shuffled rounds
after warmup. The controlled case supplies a non-cancelled atomic flag and
therefore intentionally uses the ordinary path. Measured wall median
milliseconds:

| Case | Prior bc96a5d | Optimized | Speedup |
|---|---:|---:|---:|
| Narrow call loop | 37.130 | 27.819 | 1.33x |
| Wide call loop | 108.441 | 97.604 | 1.11x |
| Scalar Int loop | 20.052 | 2.491 | 8.05x |
| Scalar controlled loop | 26.392 | 26.382 | 1.00x |

All checksums matched. CPU median ratios were 1.33x, 1.13x, 8.00x, 1.00x
respectively. Ordinary C++ new calls and requested bytes were identical
across all four inputs. These are microbenchmarks of selected prepared VM
workloads, in a shared Linux environment; no claim of general latency,
compiler-level C++/Rust superiority, p99, RSS, or improvement for
unrecognized patterns. Raw samples are in
`benchmarks/p0-vm-superinstructions-results.json`.

The native execution suite passed on both baseline and candidate: 73 checks
(including nine new named checks and thousands of low-budget differential
invocations). Tests cover warm overflow, tight fuel and allocation
thresholds, stack bound, jumps into a sequence, mixed Float fallback, and
local-local checked subtraction/multiplication. The controlled fallback
serves as a second reference execution mode for each differential case.
The exact candidate also passed all 73 checks with AddressSanitizer and
UndefinedBehaviorSanitizer; leak detection was disabled, so LeakSanitizer
qualification is not claimed.

## Reproduce from a local repository

```sh
D=$(mktemp -d)
git show bc96a5d:runtime/execute.cpp > "$D/execute-before.cpp"
git show bc96a5d:runtime/verify.cpp > "$D/verify-before.cpp"
g++ -std=c++17 -O2 -pthread -I runtime benchmarks/p0_vm_superinstructions.cpp \
    "$D/execute-before.cpp" "$D/verify-before.cpp" -lz -lzstd -o "$D/before"
g++ -std=c++17 -O2 -pthread -I runtime benchmarks/p0_vm_superinstructions.cpp \
    runtime/execute.cpp "$D/verify-before.cpp" -lz -lzstd -o "$D/after"
python3 benchmarks/p0_vm_superinstructions.py --baseline "$D/before" \
    --candidate "$D/after" --baseline-ref bc96a5d763055f5df5cf9e5874cef4dbe8127625 \
    --compiler 'GCC 14.2.0 -std=c++17 -O2 -pthread' --rounds 9 \
    --output "$D/measurements.json"
```
