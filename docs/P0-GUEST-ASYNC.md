# Guest structured async batches (P0 partial)

```vanta
fn square(x:Int)->Int { return x*x; }
fn main() {
    let result = await async square([4,2,3]);
    print(result); // [16, 4, 9]
}
```

The expression maps a statically resolved guest `Int -> Int` function across
an immutable `List[Int]`, with ordered `List[Int]` results. It is implemented
by the AST interpreter, stack VVM (`ASYNCMAP`, independently verified) and
trusted C++ AOT. LLVM/register backends reject unsupported instructions rather
than silently executing a different engine.

- 32 jobs maximum per batch; up to four CPU workers (fewer when available on
  the native pool). Native and AOT share a reusable process-wide worker pool;
  AST uses a per-batch joined Python thread pool, subject to the GIL.
- The worker graph is restricted to guest functions and pure language
  operations. No native or host capabilities, printing, untrusted text or
  nested async dispatch. The VBC verifier checks even unreachable worker code.
- Each job receives an equal deterministic portion of at most half of the
  parent's remaining step budget. Native also partitions the available
  cumulative allocation and live operand budgets and remaining frame depth.
  Worker fuel is not refunded. Child faults fail the entire batch; no partial
  results or guest exception codes escape. Native host cancellation and the
  parent's absolute deadline are inherited; workers poll cooperatively.
- AOT remains trusted compilation, not a hostile-code sandbox. AST, like
  before, has no full cumulative memory or deadline meter. Native allocation
  budgets are logical charges, not exact process RSS.

This is structured asynchronous **fanout and join**, not general futures:
the calling guest suspends until the joined batch completes. Independent CPU
workers execute concurrently; arbitrary guest continuations, I/O await,
user-visible task handles, cancellation tokens, and async embedding semantics
are still pending. Concurrent host invocations of AST batches should be
admission-controlled externally. Bounded serial native pool admission can
delay the observation of a deadline until the current pool batch completes.
