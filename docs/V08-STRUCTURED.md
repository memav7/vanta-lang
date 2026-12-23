# Vanta 0.8: structured source-language slice

All examples below compile via the same typed source checker, then lower to
checked core instructions for AST interpreter, VVM and C++ AOT. In particular,
the nominal-type check runs before representation erasure.

## Records and enums

```vanta
record Application { amount:Int, enabled:Bool }
enum Decision { Approve, Review, Decline }

fn decide(a:Application)->Decision {
    if not a.enabled { return Decision.Decline; }
    if a.amount>100 { return Decision.Review; }
    return Decision.Approve;
}
fn main() {
    let a=Application(80,true);
    print(a.amount);
    match decide(a) {
        Decision.Approve { print("approved"); }
        Decision.Review { print("review"); }
        Decision.Decline { print("declined"); }
    }
}
```

- Constructors are positional and statically checked. Records and named
  `struct` declarations allow 1–32 fields of `Int` or `Bool`.
- Record values and fields are immutable; assigning a new record to a `var`
  binding is ordinary rebinding. No field mutation, raw indexing, `len`,
  printing or implicit list coercion of structured values.
- Tag-only enums allow 1–32 variants. Only same-enum values can be compared.
  Every `match` must cover all variants exactly once; match evaluates the
  scrutinee once. Cases are lexical scopes, including payload bindings.
- No general heterogeneous field types, payload enum variants, recursive
  structured types, nested nominal lists, reflection, or generic record types
  yet. Singleton match nesting is capped at four to bound lowering expansion.

## Tuples, results, maps and sets

```vanta
fn main() {
    let t:Tuple[Int,Int]=(3,5);
    print(t.first);
    print(t.second);
    let m:Map[Int,Int]=mapInts([10,100,20,200]);
    let result:Result[Int,Int]=mapGet(m,20);
    match result {
        Ok(v) { print(v); }
        Err(k) { print(k); }
    }
    let s:Set[Int]=setInts([1,2,3]);
    print(setContains(s,2));
    print(mapContains(m,10));
    print(isOk(Ok(20)));
}
```

- `Tuple[Int,Int]` has two immutable fields `first` and `second`.
- `Result[Int,Int]` has `Ok(Int)` and `Err(Int)` constructors, exhaustive
  payload matching, and `isOk`. Recoverable values are not exception
  handling: resource faults, overflow and invalid bytecode still trap.
- `Map[Int,Int]` and `Set[Int]` are immutable, capped at 256 entries.
  `mapInts` accepts interleaved key/value ints and rejects odd lengths or
  duplicate keys. `setInts` rejects duplicate members. Constructors use
  quadratic duplicate validation at this intentionally small cap; membership
  and map lookup are linear. A missing map key returns `Err(key)`.
  This is an initial typed collection slice, not a general hash trie or
  high-performance map/set implementation.

## Bounded generic function specialization

```vanta
fn identity[T](x:T)->T { return x; }
fn forward[T](x:T)->T { return identity[T](x); }
fn main() {
    print(forward[Int](42));
    print(forward[Bool](true));
}
```

One explicit parameter named T, with two permitted concrete types: Int and Bool.
Both specializations are eagerly and independently checked, including unused
specializations. Explicit type arguments are required and may be T within a
template. Generic type parameters nested in collection annotations are
rejected. No type constraints, arbitrary type argument sets, inference,
generic data declarations or closures yet.

## Representation and embedding trust boundary

The original checked source AST is nominal. Its lowering uses immutable
`List[Int]` for records, tuple, Result, map and set, and `Int` tags for enum.
This is a pragmatic cross-engine compatibility step, **not a new native
compact record layout**. Generated code is independently checked again.
User-written names beginning `__v8_` are rejected. All helpers, specializations,
and functions with structured parameter or return shapes are internal and
mangled under that prefix. A nominal return from main is rejected.

Raw VBC 2 encodes the erased core types, not proof of nominal source checks.
Embedders should reject calls to internal `__v8_` symbols, use compiler-produced
artifacts from trusted provenance, and expose primitive typed wrappers rather
than permit callers to forge nominal representations. A separately supplied raw
bytecode artifact cannot be treated as proof that high-level source validation
was performed.

## Verification

`tests/test_structured_v8.py` covers cross-engine output equivalence,
deterministic bytecode, nominal confusion and raw representation rejection,
exhaustive match/case scope, malformed collections, reserved identifier
protection, generic specialization and embedding boundary mangling.
`examples/v08_structured.vanta` exercises every implemented structure.
