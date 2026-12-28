# Guest structured async scopes (P0 partial)

Two CPU-only structured async forms are available:

~~~vanta
fn square(x:Int) -> Int { return x*x; }
fn main() {
    let result = await async square([4,2,3]);
    print(result); // [16, 4, 9]

    var independent = 0;
    async results = square([1,2,3]) {
        // This continuation runs while the independent workers may execute.
        for n in [1,2,3,4] { independent=independent+n; }
        print(independent); // 10
    } // mandatory join; results becomes bound only here
    print(results); // [1, 4, 9]
}
~~~

The immediate expression maps a statically resolved guest Int -> Int
function across an immutable List[Int] and waits. The scoped statement
starts the jobs, continues the calling guest's independent lexical block,
then joins and declares the immutable result. The worker input is a snapshot:
parent reassignment cannot modify it. Results preserve input order.

Both forms are implemented by the AST interpreter, stack VVM (independently
verified ASYNCMAP, ASYNCBEGIN, ASYNCEND) and trusted C++ AOT.
Register and direct LLVM backends reject unsupported async instructions.

## Scheduling, budgets, and fault semantics

- A process-wide guest scheduler in each native runtime/AOT binary has up to
  **4 workers and 128 outstanding jobs**, including running jobs. A batch
  contains at most **32 jobs**. Admission is atomic and nonblocking; excessive
  concurrent work fails closed rather than extending an unbounded queue.
  This scheduler is separate from trusted native kernel worker pools.
- The AST similarly uses one process-wide Python executor with 4 workers and
  admission accounting for up to 128 jobs; the GIL limits CPU parallelism.
  AST cancellation keeps queue capacity charged until queued callbacks finish.
  Cancelling a native queued batch removes its not-yet-running jobs promptly.
- The worker graph permits only guest functions and pure language operations:
  no native/host capabilities, printing, untrusted text, or nested async.
  VBC verification checks worker graphs even in unreachable instructions.
- Child fuel and cumulative native allocation receive equal deterministic shares
  of no more than half the parent's available budget, without refunds. For a
  scoped overlap, native execution also leases at most half the currently
  free live operand slots, unavailable to the parent until a join or unwind.
  Workers use the remaining frame-depth limit. Scheduler overhead and immutable
  results are bounded; logical allocation charges are not exact process RSS.
- Native host cancellation and absolute deadlines propagate to workers. A
  waiting native parent polls its host controls every 2 ms, removes queued
  jobs on cancellation, and joins active callbacks, which poll cooperatively.
  Fatal traps or parent guest exceptions cancel and join outstanding work
  before the function unwinds; no worker outlives the scope.
- A failed worker cancels siblings and causes the whole join to trap; no partial
  results or child exception codes escape. Any independent continuation
  effects (for example parent output) already completed are not rolled back.
- A scope cannot directly nest another scope or immediate async expression,
  enter exception handlers, or return before joining. It cannot begin in a
  protected region. Parent functions called within a continuation can start
  their own scopes, subject to the shared scheduler bound and native leases.
- AOT remains trusted compilation; AST and AOT lack full native cumulative
  memory/deadline accounting.

## Remaining P0 concurrency limits

This is a real **overlapping lexical continuation with a mandatory join**, not a
general coroutine, transferable future or arbitrary awaitable task handle.
General async functions, first-class futures, async I/O capabilities and
nonblocking embedding APIs remain open, as do register and LLVM async parity.
Guest workers cannot access ambient filesystem or network authority. Cross-
platform and large-scale scheduler performance audits are still required.

## Validation

The guest async scope tests, immediate async tests, and native async pool
test cover cross-engine continuation results, input snapshot semantics, empty
and repeated batches, scheduler saturation, cancellation/RAII join, ordered
results, parent/worker failures, embedding live-stack leases, strict Linux
sandbox, hostile raw VBC control-flow and worker effects, and concurrent host
stress.
