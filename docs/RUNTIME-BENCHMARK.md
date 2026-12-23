# Runtime performance notes

The dedicated VVM is a C++17 bytecode interpreter. It is compiled as a native
executable, but it does not compile individual Vanta applications to machine code.

Measure using `python3 -m examples.benchmark_runtime` after `make runtime`.
The benchmark uses the same deterministic integer loop and output in both engines.
It reports process-wall-clock elapsed time including launcher startup and parsing
(or bytecode loading), with repeat samples and a median. It is not a claim about
production p99 network latency, concurrent workloads, RSS, or streaming goodput.
Benchmark measurements are hardware-, workload- and build-dependent.

Resource accounting in VVM is an approximate cumulative budget; it does not
provide an exact measurement or hard limit of resident memory. The intended
production architecture must add managed heap/arena accounting, concurrency
scheduling, JIT/AOT and deterministic profiling.
