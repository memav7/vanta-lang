# Vanta language guide

This guide covers the Vanta 1.0 source language as all three engines
(source interpreter, native VVM, AOT) run it. Every construct shown here
appears in an example under [`examples/tour`](../examples/tour). Those examples
have golden outputs, and `tests/test_tour_examples.py` checks them on every
engine.

Vanta is a bounded, embedded compute and policy language. A program is a set
of typed functions. A host (the CLI, the C ABI or the Python SDK) calls
`main` or another named entry point. There is no ambient I/O: no files,
sockets, clock or environment. The only effects are `print` and whatever
narrow capabilities the host chooses to register.

## Program structure

```vanta
// Line comments start with // or #.
import "math.vanta";            // local module, resolved inside the project root

fn main() {
    print(doubleValue(21));
}
```

- Top-level items are `fn`, `record` (or `struct`) and `enum` declarations.
- The CLI entry point is `fn main()`. Embedded hosts can invoke any function
  with scalar parameters and a scalar result.
- Semicolons end statements. A trailing semicolon before `}` is optional.

## Types

| Type | Literals and notes |
|---|---|
| `Int` | Signed 64-bit, e.g. `42`, `-7`. Overflow is a fatal fault, not a wrap. |
| `Float` | IEEE double, e.g. `0.75`, `1e3`. Literals must be finite. |
| `Bool` | `true`, `false` |
| `String` | `"text"`, JSON escapes (`\n`, `\"`, `\u00e9`). Immutable UTF-8. |
| `List[T]` | `[1, 2, 3]`, immutable, at most 100,000 items, nestable (`List[List[Int]]`). |
| `Option[T]`, `Result[T, E]` | `Some(x)`, `None`, `Ok(x)`, `Err(e)`. See [Errors](#errors). |
| `SortedMap[K, V]`, `SortedSet` | Built with `sortedMap(keys, values)` / `sortedSet(items)`. Scalar keys and values. Keys must already be strictly increasing (they are validated, not sorted). |
| `Bytes`, `PackedInts`, `SortedInts` | Binary data and packed integer vectors. See [Data](#binary-data-and-packed-vectors). |
| records, enums | User-defined, nominal. See below. |
| `UntrustedString` | Produced by `untrusted(...)`. It cannot be printed or compared until a host capability validates it. |

Type annotations on `let`/`var` are optional when the type can be inferred.
Function parameters and non-`Unit` results must be annotated.

## Bindings

```vanta
let limit: Int = 100;    // immutable: assigning to it again is a compile-time error
var count = 0;           // mutable
count = count + 1;
```

Inner blocks may shadow an outer binding. The outer value is unchanged after
the block.

## Operators

| Operators | Meaning |
|---|---|
| `+ - * %` | Int or Float arithmetic. `%` is floor modulo (`-7 % 3` is `2`). `+` also concatenates two `String`s, but nothing else: use `intToString` and friends. |
| `/` | Always produces a **Float**, even for two Ints: `17 / 5` is `3.4`. For Int results use `intDiv(17, 5)` (`3`) or a Float-to-Int conversion. |
| `== != < <= > >=` | Comparison. Int and Float compare exactly (`2 == 2.0` is `true`). Strings compare lexicographically. |
| `&& \|\| !` or `and or not` | Boolean logic, short-circuiting. |
| `?` | Postfix early return for `Option`/`Result` (see below). |

Integer overflow, division or remainder by zero, and out-of-bounds indexing
are **fatal runtime faults**. They stop execution with a diagnostic and
cannot be caught.

## Control flow

```vanta
if score > 90 { print("high"); } else if score > 50 { print("mid"); } else { print("low"); }

while n > 0 { n = n - 1; }

for item in [1, 2, 3] { total = total + item; }
```

Loops are bounded by the step budget the host provides (CLI default:
`--max-steps 100000`).

## Functions and generics

```vanta
fn gcd(a: Int, b: Int) -> Int {
    if b == 0 { return a; }
    return gcd(b, a % b);
}

fn firstOf[T](a: T, b: T) -> T { return a; }
print(firstOf[String]("left", "right"));
```

Recursion depth is capped at 128 frames. Generic functions take one type
parameter, and calls must name the scalar type explicitly (`f[Int](x)`). There
are no closures or first-class functions.

## Records and enums

```vanta
record Point { x: Int, y: Int }
enum Size { Small, Medium, Large(Int) }

let p = Point(3, 4);       // positional constructor
print(p.x);                // field access; records are immutable

match classify(shape) {
    Size.Small { print("small"); }
    Size.Medium { print("medium"); }
    Size.Large(area) { print(area); }
}
```

`match` must be exhaustive. The checker rejects a match that misses a variant.
An enum variant carries at most one payload.

## Errors

Vanta has no exceptions. A recoverable failure is a typed value:

```vanta
fn parsePercent(v: Int) -> Result[Int, String] {
    if v < 0 { return Err("negative"); }
    return Ok(v);
}

fn discounted(price: Int, pct: Int) -> Result[Int, String] {
    let p = parsePercent(pct)?;      // on Err, return it from discounted immediately
    return Ok(price - intDiv(price * p, 100));
}

match discounted(200, 25) { Ok(v) { print(v); } Err(e) { print(e); } }
```

`?` works the same way on `Option` (it returns `None` early). Anything
unrecoverable, such as overflow or an exceeded budget, is a fatal fault (see
[Operators](#operators)).

## Built-in functions

| Area | Functions |
|---|---|
| Core | `print(x)`, `len(list or string)`, `untrusted(string)` |
| Conversions | `intToString(Int)`, `floatToString(Float)`, `boolToString(Bool)`, `intDiv(Int, Int)`, `truncateToInt(Float)`, `floorToInt(Float)`, `ceilToInt(Float)`, `roundToInt(Float)`. See [Conversions](#conversions). |
| Sorting and search | `sortInts(List[Int])`, `binarySearch(sorted, x)` (index or -1), `topInts(list, k)`, `sortedInts(list)`, `sortedSearch(SortedInts, x)` |
| Sorted collections | `sortedMap(keys, values)`, `sortedMapFind(m, k) -> Option[V]`, `sortedMapContains(m, k)`, `sortedSet(items)`, `sortedSetContains(s, x)` |
| Bytes and text | `utf8Encode/utf8Decode`, `asciiEncode/asciiDecode`, `latin1Encode/latin1Decode`, `bytesFromHex`, `bytesToHex`, `byteLength`, `byteAt` |
| Packed vectors | `packInts`, `packedCount`, `packedWidth`, `packedAt`, `packedToList`, `packedSum`, `packedSumSquares`, `packedDot`, `packedParallelDot`, `packedVectorAdd`, `packedSumWhere`, `packedSerialize`, `packedDeserialize`, `simdBackend` |
| Compression | `gzipCompress(bytes, level)`, `gzipDecompress(bytes, maxOutput)`, `zstdCompress`, `zstdDecompress` (decompression always needs an output cap) |

Database reads such as `dbReadIntsByText` exist only on the source interpreter
and only with an operator manifest (`--db-config`). See [USAGE.md](USAGE.md).

## Conversions

```vanta
print("total = " + intToString(15));       // "total = 15"
print(floatToString(0.1 + 0.2));           // exactly what print shows: 0.30000000000000004
print(intDiv(-17, 5));                     // -4: floor division, consistent with %
print(roundToInt(2.5));                    // 3: half away from zero (-2.5 gives -3)
print(truncateToInt(-2.7));                // -2
print(floorToInt(-2.5));                   // -3
print(ceilToInt(-2.5));                    // -2
```

- The `...ToString` functions return the same text `print` produces, on every
  engine.
- `intDiv(a, b)` rounds toward negative infinity, so
  `a == intDiv(a, b) * b + a % b` always holds. `intDiv(x, 0)` faults with
  "division by zero". `intDiv(-9223372036854775808, -1)` faults with "integer
  overflow".
- A Float-to-Int conversion faults with "Float to Int conversion out of range"
  when the result does not fit in a signed 64-bit Int.
- Arguments are not converted implicitly: `truncateToInt(5)` is a type error,
  so write `truncateToInt(5.0)`.
- These names are reserved, and user functions can't use them.

## Binary data and packed vectors

```vanta
let a: PackedInts = packInts([1, 2, 3, 4]);   // stored at the narrowest width that fits
print(packedDot(a, packInts([10, 20, 30, 40])));
let wire = packedSerialize(a);
let back = packedDeserialize(gzipDecompress(gzipCompress(wire, 6), 4096));
```

## Tests

```vanta
fn test_leap_2024() -> Bool { return isLeapYear(2024); }
```

`vanta test file.vanta` runs every zero-argument `test_*` function that returns
`Bool`, on the native VM.

## Resource limits

| Limit | Default | Where set |
|---|---|---|
| Steps | 100,000 (CLI), 1,000,000 (SDK) | `--max-steps`, `Limits(steps=...)` |
| Allocation | 64 MiB | `--allocation-mib`, `Limits(allocation_bytes=...)` |
| Call depth | 128 | fixed |
| List items | 100,000 | fixed maximum |
| Source size | 1,000,000 chars (256 KiB via SDK) | fixed |

## Known limitations in 1.0

These gaps are deliberate for 1.0, or are under consideration for later releases:

- There is no string formatting or interpolation. Build text with `+` and the
  `...ToString` conversions. There is no parsing from String to number.
- Lists are immutable, and there is no list concatenation or append. Build
  results with the provided kernels, or return scalars.
- Generics are limited to single-parameter scalar specialization. There are no
  closures, traits or user-defined generic types.
- There is no general I/O, time, randomness or networking inside the language.
  These are host capabilities by design.
- `sortedMap`/`sortedSet` validate but do not sort their input. Unsorted or
  duplicate keys are a fatal fault. Sort Int keys first with `sortInts`.
- Tuples are limited to the internal Int-pair form and cannot be printed.
