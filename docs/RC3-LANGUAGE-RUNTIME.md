# RC3 language and execution contract

The compiler emits VBC3; the updated runtime also loads verified VBC2. Older runtimes need an upgrade to run new compiler output. Bytecode compatibility is not frozen until GA.

The existing C ABI remains usable. The additive `vanta_program_invoke_timed` and Python `Program.invoke(..., timeout_ms=...)` enable cooperative deadlines. Native VM users can supply an atomic cancellation flag. Native kernels are not forcibly preempted and cancellation is not an isolation boundary.

Scalar `Option`, typed `Result` propagation, and immutable sorted maps and sets are demonstrated in `examples/rc3_collections.vanta`. Constructors require sorted unique keys. Lookup is logarithmic, but construction is budgeted; the 1024-entry structural cap does not guarantee completion under default fuel. Existing integer Map/Set remain unchanged. Arbitrary nested collections, native exception unwinding and structured embedding ABI remain out of scope.

CI adds sanitizer and bytecode verifier fuzz jobs and an expanded OS/architecture matrix. Runner execution must be verified separately.
