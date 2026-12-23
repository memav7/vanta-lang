# Experimental embedding SDK (Vanta 1.0.0-rc1, ABI v1)

The SDK hosts verified VANTA-BC artifacts inside C, C++, or Python processes. It exposes a deliberately small typed ABI, not unrestricted foreign-function access.

## Build and try it

Build the shared library (C++17, zlib and libzstd development libraries):

```sh
make embed
python3 -m examples.embed_python
python3 -m vanta compile examples/embedding.vanta -o build/embedding.vbc
# Linux
g++ -std=c++17 examples/embed_cpp.cpp -Lruntime/build -lvanta_embed \
    -Wl,-rpath,"$PWD/runtime/build" -o build/embed_cpp
build/embed_cpp
# compile and run the ABI smoke test as C11 (Linux)
cc -std=c11 runtime/test_embed.c -Lruntime/build -lvanta_embed \
    -Wl,-rpath,"$PWD/runtime/build" -o build/test_embed_c
build/test_embed_c
python3 -m unittest discover -s tests -p test_embed_v8.py -v
```

On macOS the shared library name is `libvanta_embed.dylib`; use the platform linker and ensure library discovery (RPATH). Only Linux was exercised for this SDK. Without a native build, Python embedding tests are explicitly skipped.

Python usage:

```python
from vanta.embed import Program, Limits

with Program.compile("""
fn add(a: Int, b: Int) -> Int { return a+b; }
fn main() {}
""") as program:
    result = program.invoke("add", 20, 22, limits=Limits(steps=1000))
    assert result.value == 42
    assert result.stdout == ""
```

The Python source compiler is a host-side dependency. The native C ABI receives bytecode only and always runs independent verification; it may reject a compiler artifact if the engines disagree.

## Stable scalar ABI

The public contract lives in `runtime/embed.h`. Check `vanta_abi_version()` first. `vanta_program_load()` returns an opaque verified program handle; `vanta_program_invoke()` calls a named guest-defined function and returns an independent result handle only on full success. A single program can be reused; each invocation gets a fresh machine, resource budgets and output. The program handle retains immutable verified, predecoded bytecode from load time. Invocations reuse that preparation, but do not share guest state. Preparation consumes host memory and is logically charged against the invocation allocation budget.

- Types: Unit, signed 64-bit Int, finite Float, Bool, UTF-8 String. UTF-8 strings are pointer/length pairs with embedded NUL support. Inputs are copied; both result and captured stdout are returned by borrowed read-only views until destroyed. Python returns copied immutable values.
- No List, maps, records, opaque bytes or native pointers cross the ABI; host can translate application data to permitted scalar functions. A non-scalar entrypoint is rejected before execution.
- Source compiler-generated functions and functions accepting or returning nominal structured values are mangled into the reserved `__v8_` namespace and cannot be host entrypoints. This prevents bypassing a source-level enum check by supplying its erased integer representation. The host can expose a scalar adapter which constructs typed values within the guest. Raw externally authored VBC cannot attest source-level nominal semantics; verify artifact provenance separately.
- Function target is explicit and guest-defined; the host must choose/allowlist its public API. The host-provided String is a trusted scalar, not automatically tainted. Do not pass secrets or untrusted text into functions which might log or otherwise reveal them. The SDK does not grant ambient database, network or filesystem access. Plugin/callback API, safe foreign native operations and secret-handle capability integration are future work.
- Bytecode size is capped at 4 MiB; host string and stdout/result budgets at up to 1,000,000 bytes; 128 scalar parameters upper bound, verified VM signatures may cap lower; all VM execution/stack/list/allocation limits are enforced. Return String and printed output share the VM's logical output budget. Temporary verifier/loader/program allocations, native dependency memory and process RSS are not fully represented by the allocation budget.
- Check statuses; runtime and verifier diagnostics are intentionally generic and contain no guest-controlled text. Failed calls never release partial stdout or result. No exception crosses the C ABI.
- Call destroy functions exactly once per live handle. NULL may be destroyed safely. Host pointers must be valid accessible buffers; C cannot validate dangling pointers or arbitrary address values. Results own their payload and can outlive the program. Host must synchronize pointer lifetimes; Python serializes calls/close for a single program. All allocations are freed by their owning API.
- ABI versioned struct layouts are fixed for a given target architecture and compatible compiler ABI; do not interpret memory structs as portable wire serialization.

**Security boundary:** VM bytecode verifies structural control flow, statically inferred stack and local types, and definite assignment; runtime values/tags/limits remain checked. Neither this shared library nor the interpreter is certified as a production security sandbox. For adversarial workloads, apply independent process/container isolation, limits on wall-clock, concurrent requests and RSS, and host access controls. Native operation cancellation and external capability scheduling are not provided.
