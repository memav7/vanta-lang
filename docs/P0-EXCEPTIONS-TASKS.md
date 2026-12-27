# Typed exceptions and native structured task scope

Development-only extension to the verified language. No new GA tag.

## Guest exceptions

```vanta
fn check(code:Int)->Int {
    if code!=0 {throw code;}
    return 1;
}
fn main() {
    try {
        print(check(42));
    } catch(code:Int) {
        print(code);
    } finally {
        print("complete");
    }
}
```

`throw` accepts an Int application error code, never arbitrary opaque or tainted
values. `catch(code:Int)` binds the code immutably inside the handler. A
`try` requires a catch, a finally, or both. On normal return, caught/uncaught
application throw, or explicit return, finally executes its metered cleanup
before the original control transfer (unless cleanup itself returns or throws,
which overrides the original transfer). Cleanup has the enclosing lexical
scope, not the body/catch locals. Nested try/catch/finally and call unwinding
are supported by the source interpreter, checked bytecode VM and trusted C++
AOT. Uncaught exception payloads are redacted at public execution boundaries.

Fatal runtime traps are **not catchable** (overflow, cancellation, step/memory
limits, invalid bytecode, etc.). They also **do not run guest finally code**;
the host and native frame destructors release owned resources without executing
untrusted cleanup. The language has no unmanaged guest resource authority.
Cleanup uses the ordinary fuel budget; no unbounded emergency cleanup is
permitted. This distinction is intentional, not Java-compatible exception
semantics.

Bytecode adds `TRY <forward target>`, `ENDTRY` and `THROW` to the
development VBC3 instruction set. Older runtimes fail closed on unknown
instructions. TRY/ENDTRY require empty operand stacks; the handler receives
only an Int error code, with its own handler popped. The verifier checks target
bounds, handler-stack equality at CFG joins, definite assignment, stack
heights and typed throw operands. It adds conservative exceptional edges at
TRY and protected user calls. The source checker and runtime bound per-frame handler depth to 32,
charges handler storage and releases live stack and frame counters on unwind.
No C ABI struct changes. LLVM scalar lowering rejects exception instructions.

The VM test suite exercises malicious targets and operands, repeated unwind
with tight frame/operand budgets, nested rethrow and fatal-trap separation.
Source differential tests cover the interpreter, VM and C++ AOT.

## Native host-owned task scope

`runtime/task_scope.hpp` is a C++17 API for concurrent calls to immutable
verified programs. It is **not guest async/await syntax** and does not provide
guest continuations.

```cpp
#include "task_scope.hpp"
// p is a vvm::PreparedProgram, and x/y are scalar vvm::HostValue arguments.
vvm::Limits limits;
limits.timeout_ms = 2000;
vvm::TaskScope scope(p, limits, 4, 2); // maximum 4 tasks; two workers
auto a = scope.submit("compute", {x});
auto b = scope.submit("compute", {y});
auto left = scope.await(a);
auto right = scope.await(b);
scope.join();
```

* Fixed capacity 1–32 tasks, 1–8 worker threads per scope; owner-only
  submit/await/join. No guest-visible capability or detached child.
* The scope partitions total step, allocation, output and operand limits by
  configured capacity, not submission timing. Frame/list/string limits remain
  per child. It owns a common monotonic deadline and cancellation flag.
* Every child has independent VM state, output and immutable prepared code.
  Failure cancels siblings; unsuccessful children never expose partial
  output/error text. Await handles are single-use. Explicit join waits for all
  submitted children; destruction always cancels unfinished work and joins all
  worker threads. Previously retrieved successful results are not rolled back.
* Cancellation is cooperative and native kernel calls may delay checkpoints.
  Host metadata, thread stacks, shared pool and C++ allocation overhead are
  outside the logical guest allocation accounting. No global host-wide thread
  limit, guest task continuations or streaming I/O is claimed. The caller must
  use process isolation for adversarial workload deadlines and RSS limits.

The native task scope test covers capacity, out-of-order awaits, consumed
handles, child failure, cancellation, deadline, fuel, scope destruction and
invalid worker bounds. Native guest syntax, scheduler sharing across scopes,
and cancellation-aware suspend/resume bytecode remain release gates.
