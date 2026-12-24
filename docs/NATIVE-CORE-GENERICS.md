# Native-core development: scalar generic containers

Vanta now specializes a single explicit type parameter `T` into Int, Bool,
Float and String in scalar list and container signatures, function returns,
and local declarations. Existing typed representations are reused; there
are no changes to guest privileges, bytecode opcodes or the embedding ABI.

```vanta
fn first[T](items: List[T]) -> Option[T] {
    if len(items) == 0 { return None(); }
    return Some(items[0]);
}
fn requireFirst[T](items: List[T]) -> Result[T, Int] {
    match first[T](items) {
        Some(value) { return Ok(value); }
        None { return Err(1); }
    }
}
fn checkedFirst[T](items: List[T]) -> Result[T, Int] {
    let value = requireFirst[T](items)?;
    return Ok(value);
}
fn main() {
    match checkedFirst[String](["approved"]) {
        Ok(value) { print(value); }
        Err(code) { print(code); }
    }
}
```

Other supported dependent scalar type forms include `Result[Int,T]`,
`Result[T,T]`, `SortedMap[T,String]`, `SortedMap[T,T]`, and
`SortedSet[T]`. The compiler checks **all four specializations**, including
unused ones. Type arguments remain explicit. A second independent template
parameter, generic nested lists, non-scalar/nested Option or Result payloads,
closures, type constraints and inference are not implemented. The type checker
rejects these rather than generating partial or unsupported AOT code.

Run the same executable example through the three engines:

```sh
make runtime
python3 -m vanta run examples/native_core_generics.vanta
python3 -m vanta run examples/native_core_generics.vanta --engine vm
python3 -m vanta aot examples/native_core_generics.vanta -o /tmp/vanta-generics
/tmp/vanta-generics
```

Four dedicated new test groups and 18 existing structured/collection groups
passed, including native VM and compiled AOT parity, deterministic bytecode,
typed error propagation and invalid-specialization rejection. The example
includes String, Bool, Float and Int, generic sorted lookup/membership, and
the existing typed question-mark error propagation syntax. This does not
implement Java-style catch/throw or general exception unwinding.
