# P0: Adaptive checked integer reductions

The previous native-core AOT sum optimization proved a 4,096-element block
using an unsigned modular candidate and signed-prefix range bound. After two
failed coarse proofs it replayed the entire remaining list with checked scalar
addition. That path regressed a fixture with wide cancelling pairs embedded
among narrow elements.

The new reduction retries an unprovable coarse block in 256-element blocks,
starting from the same position and exact incoming sum. Unprovable fine blocks
are replayed using the original checked addition. Sixteen successful fine proofs
promote to the coarse mode again; four consecutive failed fine proofs abandon
speculation and process the remainder using scalar checked arithmetic. The
larger adaptive function is kept out of the tiny-list hot path on GCC/Clang.

## Correctness and resource invariants

* The signed-prefix proof is unchanged; every *accepted* block satisfies the
  absolute-magnitude bound for every mathematical prefix starting from its
  exact incoming accumulator. No wrapped value is returned without proof.
* A failed proof never changes the accumulator. Retrying a smaller prefix or
  replaying the original ordered additions is safe, including cancellations
  that would hide an earlier overflow.
* Coarse-to-fine retry cannot loop indefinitely: the retry switches to fine mode
  at that offset; any subsequent success or checked replay advances by a
  positive count. A coarse failure adds at most one pass over that block; a
  fine failure adds at most one additional fine pass before replay.
* The original forward precharged fuel and reversed-loop trap ordering are
  unchanged, as are frame, list-size, and output restrictions. No new allocation
  or guest I/O privilege is needed. AOT native code still is not a full sandbox.

The existing two generated-AOT differential tests pass with extra adversarial
cases (fine/coarse boundaries, promotion, full-width scalar abandonment,
changing signed headroom, trap-before-cancellation, and exact budget
precedence). The enlarged signed-prefix harness also passes GCC UBSan.

## Reproduce

```sh
python3 -m unittest discover -s tests -p test_native_core_aot_sum.py -v
python3 benchmarks/p0_dense_sum.py --native-cpu --rounds 9
```

The benchmark extracts exact previous checkpoint 43ece09, builds identical
generated C++ for both trees with GCC 14.2.0 / C++17 / `-O3 -flto -DNDEBUG
-pthread -march=native` and checks every checksum. Nine randomized
interleaved measured rounds after warmup; wall time inside each reduction loop.
The CPU is shared; microbenchmark timings vary, and do not imply a universal
language ranking. Whole-process high-water RSS comes from a fresh native
`wait4` launcher; it includes startup, fixture and runtime rather than
incremental allocation. All raw samples, SHA-256 hashes and compiler flags are
in `benchmarks/p0-dense-sum-results.json`.

| Fixture | Prior AOT ms | New AOT ms | Checked C++ ms | Prior/new |
|---|---:|---:|---:|---:|
| Narrow forward (90,000 x 512) | 4.200 | 4.749 | 37.062 | 0.88x |
| Narrow reverse (90,000 x 512) | 4.555 | 4.320 | 28.663 | 1.05x |
| Wide early | 4.794 | 4.387 | 29.182 | 1.09x |
| Wide late | 4.970 | 5.338 | 30.441 | 0.93x |
| Dense intermittent wide pairs | 35.438 | 7.485 | 27.361 | **4.73x** |
| All-wide alternating pairs | 29.629 | 29.139 | 29.652 | 1.02x |
| Tiny (16 x 2,000,000) | 29.260 | 21.236 | 23.402 | 1.38x |

Median peak RSS was 2,304 KiB for all three dense-input variants, 1,664 KiB
for tiny-input variants. This is no detectable increase in the process peak
at this granularity, not a guarantee about RSS for general applications.
The dense intermittent-wide regression has improved on this fixture; the
all-wide fixture remains on the ordered fallback. Forward and wide-late
medians were 13% and 7% slower, respectively, in the final measured run;
an earlier run of the same C++ implementation observed forward 4.293→4.183 ms
and wide-late 4.941→4.656 ms, indicating the shared-host variability. These
potential regressions should still be monitored under dedicated-host load.
The direct C++ loop does not include guest accounting and is a selected
algorithmic comparison, not a comparison to the best possible C++ code.

Rust was not installed in the execution environment. The script supports a
checked Rust reference against the exact dumped fixture when a local rustc
is available (use `--require-rust` to make this mandatory). The Rust
reference uses ordered checked additions without guest accounting and is not
qualified by this run. Representative service-scale multicore/p99 memory and
cross-language performance are not established.

## Remaining full register VM gate

The native VM currently has verified textual VBC, immutable decoded prepared
code, typed definite-assignment and CFG stack-shape checking, and guarded
local-register superinstructions. This is not yet a universal register VM.
A full implementation should derive an explicit register layout from the
same verified CFG (locals plus source-stack slots with fixed per-block join
locations); retain original program counters, handler stack compatibility,
and exact per-op fuel/stack/allocation trap ordering. Exception edges must
clear dead stack slots and restore their handler input state. Guest calls
must preserve borrowed payload lifetimes while suspended and maintain the
global frame and live-stack budget. Any guest arithmetic fast path needs a
checked overflow and non-finite-float policy, not unchecked native
arithmetic. Cooperative cancellation polling and original control-mode
semantics must be preserved. Register metadata must be bounded and accounted
for during preparation. A new external register artifact format should only
be introduced once independently verified; internal lowering from already
verified VBC avoids exposing a new parsing attack surface.

Differential tests must cover all opcodes, exceptional CFG joins, branch
entries at instruction boundaries, mutable and immutable values, low-budget
trap precedence (fuel, allocation, stack, frame, output), call depth,
cancellation/deadlines, deterministic output, and malformed control flow.
Optimized scalar paths existing today do not fulfill that broader gate.
