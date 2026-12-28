# Direct LLVM immutable records and closure values

The trusted Linux x86-64 LLVM compiler now lowers the compiler-private
numeric/Boolean/string/record primitives used by nominal records, generic enums,
finite options/results, sorted maps/sets and first-class closures. It does
not expose raw record access in the source language or introduce a new host
ABI for opaque values.

## Example

```vanta
fn makeAdder(n:Int)->Fn[Int,Int] {
    let add:Fn[Int,Int]=fn(x:Int)->Int capture(n:Int) {return x+n;};
    return add;
}
fn hot(n:Int)->Int {
    let fs=[makeAdder(n),makeAdder(n+1)];
    let a=fs[0];let b=fs[1];
    return a(2)+b(3);
}
fn main(){}
```

The compiler's checked closure
dispatch and snapshot captures remain ordinary typed guest functions and
immutable record operations. For the supported syntax see
`tests/test_p0_llvm_records.py`.

## Native invariants

- Record nodes store length, depth and explicitly tagged immutable fields.
  Primitive fields support Int, Bool, Float and trusted UTF-8 String; nested records are references
  to previously built immutable nodes. Each dynamic access checks both the
  field index and its exact encoded type. No raw guest pointers are accepted
  from host arguments or returned to the host.
- Each append allocates/copies the old fields and the new field in the shared
  bounded 8 MiB invocation arena. Maximum 32 fields and record nesting depth
  16 match the VM's record limits; no reference cycles can be created.
- Native calls charge their dispatch and argument validation ticks, and append
  charges the number of copied/added fields. Record-aware lists retain exact
  recursive type conformance charges without opening opaque equality.
- Domain, bounds, allocation, and field-type errors remain fatal traps.
  They cannot be caught as guest exceptions. The arena is freed on return or
  failure, and trusted native host code cannot access its internal handles.
- Numeric, Boolean, trusted string and nested record capture snapshots and compiler-lowered
  closure dispatch graphs are supported. Native calls not in this limited
  allowlist remain compile-time errors.

The external scalar and primitive-collection ABI is unchanged; records,
closure values, lists of records, strings, untrusted data and arbitrary
native capability calls remain unsupported across that ABI. Internal trusted string literals, bounded concatenation, code-point length,
lexicographic comparison, equality (including nested lists), record fields
and closure captures are supported. The 1,000,000 UTF-8 byte per-value cap
and shared 8 MiB invocation arena are checked. Length counts Unicode scalar
values, not bytes or grapheme clusters; content comparison charges the same
length-dependent fuel as the stack VM. No untrusted or opaque conversion is
provided; UTF-8 validity is derived only from compiler-validated literals
and preserved by concatenation.
Exact cumulative allocation accounting between LLVM, the stack VM and the
register VM is still not unified.

```sh
python -m unittest discover -s tests -p 'test_p0_llvm*.py' -v
```
