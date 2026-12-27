# P0 nested immutable collections

This document describes the first P0 checkpoint. The later nominal-list and record-backed nested collection extensions are documented in [P0-FUNCTION-VALUES.md](P0-FUNCTION-VALUES.md).

The AOT backend now accepts scalar-leaf list trees:

```vanta
fn sum(rows: List[List[Int]]) -> Int {
    var result = 0;
    for row in rows {
        for value in row {
            result = result + value;
        }
    }
    return result;
}

fn main() {
    var rows: List[List[Int]] = [[10, 20], [], [30]];
    let snapshot = rows;
    rows = [[99]];
    print(sum(snapshot));       // 60
    print(snapshot[0][1]);      // 20
    print(snapshot == rows);    // false
}
```

Supported scalar leaves: Int, Float, Bool, String. Types are bounded to 16
list layers, matching the VBC verifier. The list item policy remains 100,000
elements per individual list; this is not an aggregate heap quota. An empty
list is accepted with a contextual type, including inner empty rows. Indexing
is checked at each level, values are immutable, and assigning a mutable
binding replaces its value instead of mutating shared children. Iteration
preserves snapshot semantics. Structural equality, formatting and indexing
use the corresponding scalar behavior and follow source evaluation order.

AOT retains the existing packed Int-list representation and packed Bool leaf
storage; upper layers are shared immutable contiguous vectors of handles. A
list copy shares backing, not a tree clone. Nested construction charges the
outer logical item count before allocation. Structural comparisons charge fuel
for each logical node and string bytes compared; highly shared trees can have
a logical expansion larger than physical memory and therefore still trap
on the fuel budget. Existing checked Int reduction recognition remains
restricted to Int-list loops. Neither VBC opcodes nor the embedding ABI changed.

AOT is not a sandbox, does not yet provide an aggregate memory quota or RSS
guarantee, and still rejects non-scalar leaves (e.g. record values, opaque
capabilities, nested collections of Option/Result values). Interpreter-wide
aggregate logical traversal budgeting is a separate hardening item.

Run the example on all engines:

```bash
make runtime
python3 -m vanta run examples/p0_nested_collections.vanta
python3 -m vanta run examples/p0_nested_collections.vanta --engine vm
python3 -m vanta aot examples/p0_nested_collections.vanta -o /tmp/nested
/tmp/nested
python3 -m unittest discover -s tests -p test_p0_nested_collections.py -v
```

The tests include all four scalar leaves, empty rows, deepest supported list,
lexical ownership and snapshot alias behavior, evaluation order, equality of
distinct values, nested index rejection, taint rejection, static immutability,
mixed types, and fuel trapping for two highly shared, equal trees in the
native VM and AOT.
