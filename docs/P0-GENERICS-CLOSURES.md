# P0: explicit scalar generics and local snapshot closures

> Historical checkpoint. See [P0 integration status](P0-INTEGRATION.md) for finite nominal domains, records and argument inference.

This document describes the first P0 checkpoint. The later explicit first-class closure and constrained specialization design is documented in [P0-FUNCTION-VALUES.md](P0-FUNCTION-VALUES.md).

## Independent scalar type parameters

`fn select[T,U](value:T,error:U)->Result[T,U]` makes T and U independent
parameters. Existing `fn f[T]` remains supported. Every generic declaration
is eagerly specialized across Int, Bool, Float, String (4 or 16 concrete
specializations); even unused specializations are type-checked. Parameters,
returns and local annotations support existing scalar parameterized types
(Option, Result, SortedMap, SortedSet), as well as nested scalar lists up
to depth 16. Generic-to-generic calls can forward or permute T and U.

Example:

```vanta
fn choose[T,U](ok:Bool,value:T,error:U)->Result[T,U] {
    if ok { return Ok(value); }
    return Err(error);
}
fn main() {
    match choose[Int,String](true,42,"rejected") {
        Ok(value){print(value);}
        Err(reason){print(reason);}
    }
}
```

The frontend checks total projected functions (512 maximum when generic
templates are present) and charges AST expression/statement nodes generated
by specialization (200,000 maximum). Existing native verifier limits continue
to apply, including helper functions emitted during structured erasure. The
generic template limits are explicit, not unbounded recursive type inference.
Mangled names cannot be supplied in user source. Generic argument counts
must match declarations and scalar types. Nested list leaves remain scalar
for AOT; e.g. `List[Option[T]]` is rejected. Arbitrary nominal type arguments,
third or further type parameters, constraints, inference, partial
specialization and generic recursive records remain unimplemented.

## Non-escaping local closures

Syntax is explicit and statically typed:

```vanta
fn main() {
    var adjustment=10;
    let adjust=fn(x:Int)->Int capture(adjustment:Int) {
        return adjustment+x;
    };
    adjustment=100;
    print(adjust(5)); // 15
}
```

A closure declaration captures immutable snapshots of explicitly named
bindings when it executes. Its argument and result are annotated; capture
annotations are checked as ordinary immutable let initializers. Captures
may be Int, Bool, Float, String or scalar lists (up to depth 16).
Mutations to the original outer variable after the declaration do not
affect the snapshot. Captured values are ordinary immutable language values;
captures themselves cannot be assigned. Unnamed outer variables are not
visible in the lifted body. Closure declarations may occur in lexical
blocks and loops; each dynamic declaration refreshes its own snapshots.

The frontend lifts a local closure to a hidden ordinary function taking
capture snapshots as leading parameters. Each direct call in its lexical
scope is rewritten to that function. Capture aliases cannot be supplied
in user source. This preserves VBC and embedding ABI without introducing
function-pointer or heap-closure values. Lexical closure names can shadow
outer closure names, but cannot redefine declarations in their same scope
or collide with global functions, structured operations/types or registered
native capabilities. Closure calls obey existing native/interpreter fuel,
frame/local-slot and allocation limits. Lifting is bounded by a maximum of
128 generated closure functions, at most 8 captures and 16 user parameters
per closure, and the 512-function frontend expansion guard.

**Scope boundary:** closures are currently named, local and non-escaping.
They may only be called directly by name within their lexical scope.
Returning, storing in records or lists, passing closures as higher-order
arguments, nested closure declarations, recursive self-calls through closure
names, implicit capture, capturing other closures, and mutable reference
capture are deliberately rejected. Full first-class closure values need a
future checked function-value representation, ownership/lifetime semantics,
and independent bytecode verification.

## Verification

Run `python3 -m unittest discover -s tests -p test_p0_generics_closures.py -v`.
Two tests execute the same source with AST interpreter, native verifier/VM
and AOT C++ executable. Additional tests cover wrong generic arity/types,
unused invalid specialization, expansion limits, unknown and tainted
captures, snapshot immutability, scope/escape/assignment rejection, native
name conflicts and deterministic bytecode output. Existing v8/native-core
tests were adapted from rejecting all nested generic lists to rejecting
unsupported structured leaves and excessive list nesting.

`examples/p0_generics_closures.vanta` demonstrates generic error propagation,
nested generic lists, and capture-by-snapshot.
