# Vanta tour

Nine short programs, meant to be read in order alongside
[docs/LANGUAGE.md](../../docs/LANGUAGE.md). Each `NN_name.expected` file holds
the exact output; `make tour` checks every program on the source interpreter,
the native VM and the AOT backend.

```sh
make runtime embed
python3 -m vanta run examples/tour/01_basics.vanta
python3 -m vanta run examples/tour/01_basics.vanta --engine vm
python3 -m vanta aot examples/tour/01_basics.vanta -o build/basics && build/basics
python3 -m vanta test examples/tour/08_tests.vanta
python3 examples/tour/09_embed_policy.py
```

| File | Topic |
|---|---|
| `01_basics.vanta` | Types, `let`/`var`, operators, conversions, `if`/`while`/`for` |
| `02_functions.vanta` | Typed functions, recursion, generics |
| `03_records_enums.vanta` | Records, enums, exhaustive `match` |
| `04_errors.vanta` | `Result`, `Option`, `?` propagation |
| `05_collections.vanta` | Lists, sort/search, `SortedMap`, `SortedSet` |
| `06_policy.vanta` | An access-control policy returning typed decisions |
| `07_data.vanta` | Bytes, packed vectors, bounded compression |
| `08_tests.vanta` | Unit tests with `vanta test` |
| `09_embed_policy.py` | Embedding in Python with per-call budgets |
