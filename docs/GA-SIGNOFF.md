# 1.0 scope freeze and reserved names

This page is for maintainer sign-off before `v1.0.0`. It records the scope
freeze and lists every name that 1.0 reserves. After 1.0, adding a reserved
name can break existing source (a user function with that name stops
compiling), so this list is a compatibility promise. See COMPATIBILITY.md.

## Scope freeze

From the 1.0.0-rc7 developer preview until `v1.0.0` is tagged:

- Only release-blocker fixes, documentation, tests, CI and release tooling
  change. No new language features, natives, opcodes or bytecode changes.
- A fix that changes the VM, verifier, AOT runtime or C ABI needs a new green
  run on all CI jobs (10 since macOS arm64 left CI), a local macOS arm64 run
  and, after the independent security review starts, a
  note to the reviewer.
- Anything else goes to a post-1.0 list.

## Reserved function names

User source can't define a function with any of these names. The
interpreter, VM and AOT all reject it ("function name … is reserved").
`tests/test_reserved_names.py` checks that this table matches the compiler
exactly.

| Group | Names |
|---|---|
| Result and Option | `Ok`, `Err`, `Some`, `None`, `isOk`, `isSome` |
| Core | `print`, `len`, `untrusted`, `argInt`, `argInts` |
| Core conversions (new in 1.0.0-rc7) | `intToString`, `floatToString`, `boolToString`, `intDiv`, `truncateToInt`, `floorToInt`, `ceilToInt`, `roundToInt` |
| Int collections | `sortInts`, `sortedInts`, `topInts`, `binarySearch`, `sortedSearch`, `sumSquares`, `parallelSquares`, `mapInts`, `mapGet`, `mapContains`, `setInts`, `setContains`, `sortedMap`, `sortedMapFind`, `sortedMapContains`, `sortedSet`, `sortedSetContains` |
| Text and bytes | `utf8Encode`, `utf8Decode`, `asciiEncode`, `asciiDecode`, `latin1Encode`, `latin1Decode`, `byteAt`, `byteLength`, `bytesToHex`, `bytesFromHex` |
| Packed data | `packInts`, `packedAt`, `packedCount`, `packedWidth`, `packedToList`, `packedSerialize`, `packedDeserialize`, `packedSum`, `packedSumSquares`, `packedSumWhere`, `packedDot`, `packedParallelDot`, `packedVectorAdd`, `packedVectorSum`, `packedVectorSumSquares`, `packPages`, `pagedAt`, `pagedCount`, `simdBackend` |
| Compression | `gzipCompress`, `gzipDecompress`, `zstdCompress`, `zstdDecompress` |

Also reserved: every name starting with `__v8_` (compiler-generated
functions, see EMBEDDING.md).

## Reserved type names

Records and enums can't use these names: `Map`, `Option`, `Result`, `Set`,
`SortedMap`, `SortedSet`, `Tuple` and `T` (the generic parameter).

## Sign-off

| Item | Decision | Maintainer | Date |
|---|---|---|---|
| Scope freeze as above | Approved | memav7 | 2026-12-29 |
| Reserved function and type names as above | Approved | memav7 | 2026-12-29 |
| Known 1.0 limitations in LANGUAGE.md | Approved | memav7 | 2026-12-29 |
| macOS arm64 evidence from maintainer-run local tests instead of public CI (see GA-RELEASE-CHECKLIST.md) | Approved | memav7 | 2026-12-29 |
