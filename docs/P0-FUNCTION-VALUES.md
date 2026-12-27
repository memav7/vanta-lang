# P0 development: explicit function values and structured collections

## First-class closure values

An annotated declaration selects a first-class function value:

```vanta
fn makeAdder(base:Int)->Fn[Int,Int] {
    let add:Fn[Int,Int]=fn(x:Int)->Int capture(base:Int){ return base+x; };
    return add;
}
fn applyTwice(f:Fn[Int,Int],x:Int)->Int { return f(f(x)); }
fn main(){let f=makeAdder(10);print(applyTwice(f,1));}
```

A function type `Fn[P1,P2,...,R]` names its explicit parameter types followed
by its result. `Fn[R]` has no arguments. Function values can be named, aliased,
assigned through a separately declared `var`, passed to higher-order functions,
returned, stored in homogeneous lists or record-backed collections, and
captured in other first-class closures. A closure declaration is always a
`let`; captures are immutable snapshots. Annotated signatures must exactly
match the body declaration. Nested first-class declarations work with explicit
captures only. For call syntax, invoke a named local value or parameter:
bind a record field or list element to a local name before calling it.

The frontend generates hidden ordinary functions, a private immutable record
with a declaration-site tag and checked capture fields, and a type-specific
checked dispatch function. Dispatch is an ordinary bounded chain of branches,
not an arbitrary native pointer. Invalid tags trap. Guest code cannot name or
construct the raw record representation. The same erased form executes in the
AST interpreter, existing VBC VM and C++ AOT backend; new VM opcodes and C ABI
changes are not necessary. Nominal types do not cross an untrusted raw-bytecode
boundary as semantic proof; independent VBC shape verification and runtime
field checks remain necessary. Source values comply with the same VM
instruction/allocation/stack/frame limits and core immutable record
depth/field bounds. The AOT sandbox caveats remain.

A closure site can hold at most eight explicit captures and sixteen parameters.
Function type and closure lifting expansion are bounded (64 distinct function
type spellings, 128 declarations, 512 lifted/specialized source functions).
First-class captures support scalar and record-backed values, including other
typed first-class closures. Scalar-list captures continue to be supported by
legacy unannotated, non-escaping closures only. Values cannot be printed or
compared directly. Opaque capability and tainted values are prohibited as
function signatures/captures. Global function references as values, implicit
capture, function-value identity/equality, anonymous closure expressions,
recursive self-capture, direct invocation of an arbitrary expression, and
mutable reference capture remain outside the subset. The existing local
non-escaping syntax and its restrictions are unchanged.

## Explicit scalar constraints

```vanta
fn plus[T:Numeric](x:T,y:T)->T { return x+y; }
fn max[T:Ordered](x:T,y:T)->T {if x>y{return x;}return y;}
```

`Numeric` selects Int and Float; `Ordered` selects Int, Float and String;
`Scalar` and `Equatable` select Int, Float, Bool and String. Each of up to
two separately constrained parameters has an independent concrete domain.
Unconstrained means Scalar. All combinations in the selected Cartesian
product are eagerly type-checked, including unused ones. Explicit calls
outside a constraint are rejected. These are finite built-in constraints,
not a user-defined trait/interface system or arbitrary nominal type
instantiation. Existing specialization limits still apply.

## Nested nominal lists and sorted collections

`List[Row]`, `List[Option[Int]]`, and nested homogeneous lists of first-class
function values or other structured nominal elements are statically checked
before the core erases the nominal leaves. AOT uses shared immutable list
handles and the existing list item/depth bounds. Record/nominal values remain
opaque for raw printing/equality. Sorted maps now accept record-backed
values (e.g. records, typed function values, nested sorted maps and sets,
options), with strictly increasing scalar keys. Lookup returns a typed
`Option[V]`. A record can contain sorted maps/sets, first-class closure values
and record-backed options. For example:

```vanta
record Row{id:Int, labels:SortedSet[String]}
record Report{rows:SortedMap[Int,Row]}
fn main(){
    let report=Report(sortedMap([1],[Row(42,sortedSet(["approved"]))]));
    match sortedMapFind(report.rows,1){
        Some(row){print(row.id);}
        None{print(0);}
    }
}
```

The existing 1024-entry sorted-collection bound and immutable balanced tree
implementation remain. Record graphs are checked for explicit recursive
layouts; dynamic nesting (e.g. a map containing a record that contains
another map) must also fit the core record's runtime depth limit of 16.
This may reject large combinations even when individual collection sizes
fit. No hidden unbounded list materialization is introduced. Raw lists as
record fields, arbitrary record keys / set elements, unconstrained generic
records, general record-backed Result payloads, and non-scalar legacy Map
and Set parameters remain unsupported. The ordered collection families are
the supported path for nested collection values.

Run `python3 -m unittest discover -s tests -p test_p0_function_values.py -v`
after building VVM. The test exercises closure lifetime and distinct site
dispatch, higher-order arguments/returns, nested function-value and nominal
lists, record-backed maps and options, scalar constraints, deterministic
bytecode, and rejection cases across source checker, AST, VM and AOT.
The runnable example is `examples/p0_function_values.vanta`.
