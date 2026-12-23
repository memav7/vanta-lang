# Contributing

Contributions are welcome under the project's Apache-2.0 license. Only submit
work you have permission to contribute. Do not commit secrets, private customer
data, internal endpoints, binary builds or real credential files.

1. Create a branch from the default branch.
2. Install Python 3.11+, a C++17 compiler, Make, zlib, libzstd and OpenSSL
   development libraries. Install approved dependencies in a virtual environment.
3. Run `make test portability-regression` and include relevant test results.
4. Add negative and boundary tests for security and resource-limit changes.
5. For language changes, check source interpreter, native VM and supported AOT
   parity; update the bytecode specification where needed.
6. For performance changes, include benchmark inputs, flags, hardware, version,
   timings, checksums and memory trade-offs. Do not remove checks to improve a result.

Report suspected security vulnerabilities privately as described in SECURITY.md.
Do not publish a GA tag before release criteria are satisfied.
