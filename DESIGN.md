# Poet - Design

Status: design freeze for the working implementation. The `Poet.md`
wish-list and `defs` keywords table are the source of truth for the *idea*.
Where this document makes a concrete choice that the wish-list leaves open,
it is listed under "Deviations".

## What Poet is

A small domain-specific *compiled* language for gaming routines. Program is
compiled to C and built natively. No GC. Deterministic memory ownership.

## Compilation pipeline

```
.poet  -->  lexer  -->  recursive-descent parser (LL(1))  -->  AST
        -->  semantic analysis (type inference, dependency graph,
                                   const consistency, purity)
        -->  constant evaluation (const expressions folded at compile time)
        -->  C codegen  -->  clang  -->  native executable
```

CLI: `python poet.py compile <file.poet> [--run] [-o <exe>]`
`python poet.py run <file.poet>`
`python poet.py --classpath <dir> <file.poet>`

## Grammar (EBNF)

```
program      := (import_stmt | decl | statement)* EOF
import_stmt  := 'use' STRING ';'
decl         := const_decl | var_decl | func_decl
const_decl   := 'const' IDENT ':' expr ';'
var_decl     := IDENT ('!')? ':' expr ';'      # also bare 'x;' and 'x!:'
func_decl    := ('pure')? IDENT ':' (param (',' param)*)? '>' block '>;'
param        := ('const')? IDENT
block        := statement* '>;'                # in a function body a top-level
                                               # '> expr ;' return also closes it
statement    := var_decl | const_decl | func_decl | if_stmt | for_stmt
             | while_stmt | return_stmt | expr_stmt
return_stmt  := '>' expr ';'
if_stmt      := 'if' '(' expr ')' '>' block ('else' '>' block)?
for_stmt     := 'for' ':'? IDENT 'in' expr '>' block
while_stmt   := 'while' ':'? '(' expr ')' '>' block
expr_stmt    := expr ';'
expr         := assignment
assignment   := compare ('::' assignment)?
compare      := additive (('=='|'!='|'<'|'<='|'>'|'>=') additive)?
additive     := multiplicative (('+'|'-') multiplicative)*
multiplicative := unary (('*'|'/'|'%') unary)*
unary        := ('!'|'-') unary | postfix
postfix      := primary ( '(' args? ')' | '[' expr ']' )*
primary      := INT | FLOAT | STRING | 'true' | 'false'
             | IDENT
             | '(' expr ')'                      # grouped expression
             | '(' (expr (',' expr)*)? ')'       # list literal / empty list
             | 'if' '(' expr ',' expr ':' expr ')'   # ternary (depth-1 comma)
```

Key disambiguations:

- The `for` header expression stops at `>`: `range(0, n) >` cannot be read
  as "greater than" there.
- The ternary `if (cond, then : else)` is chosen by scanning the
  parenthesized contents for a depth-1 comma before parsing.
- `f: x >` (function) vs `x: 1;` (variable) is decided by a two-token peek:
  after `IDENT ':'` a parameter list ending in `>` is a function.
- `>` terminates a block and `>;` closes it; a top-level `> expr ;` in a
  function body is a return (the doc's `> a;` form).
- A trailing bare `x;` statement in a function body is an implicit
  `return x;` (the doc's `f: x >> x` prototype intent).

## Types and structural inference

| Poet type  | C type        | Notes                                    |
|------------|---------------|------------------------------------------|
| Int        | `__int128`    | 128-bit; prints and divides via runtime helpers |
| Float      | `double`      |                                          |
| String     | `char*`       | static literals, runtime concat via scratch buffer |
| Bool       | `int`         | 0/1, prints as `true`/`false`            |
| List<T>    | `poet_li/lF/lS` | dynamic growable header (len, cap, data) |
| Void       | -             |                                          |

- **Local inference for variables**: a variable declared with an
  initializer takes the initializer's type. A bare `x;` takes the type of
  its first assignment or use. A trailing bare `x;` is an implicit return.
- **Global inference for functions**: a function's return type is the join
  of explicit returns and the trailing expression. Param types are inferred
  from call sites (joined across all sites); when no call site types a
  param, body usage decides: a param that is indexed or for-in'd becomes
  `List<T>`.
- List parameters are passed as `(pointer, length)` pairs in C; inside the
  body the length is available as `<name>_len`.
- **Structural rules**: Int/Float numeric promotion (Int op Float ->
  Float), `String + String -> String`, equality and ordering on
  Int/Float/String/Bool, `&&`/`||`/`!` on Bool, ternary branches must
  unify, no implicit Bool<->Int.

## Declarations

| Poet syntax              | Meaning                                  |
|--------------------------|------------------------------------------|
| `x: value;`              | typed by `value` (local inference)       |
| `x;`                     | bare: inferred from first use/assign     |
| `const x: value;`        | compile-time constant                    |
| `x: (a, b, c);`          | list literal, fixed length               |
| `x: ();`                 | empty list (sized by first assignment)   |
| `x!: value;`             | deterministic ownership: file-scope static |
| `x :: y;`                | assignment                               |
| `a[i] :: v;`             | element assignment (bounds-checked)      |
| `f: x, y > ... >;`       | free function                            |
| `pure f: x > ... >;`     | pure function (checked)                  |
| `f: const xs, n > ... >;`| const-ref list parameter (read-only)     |
| `use "module.poet";`     | import (classpath resolution)            |

## Structs

```text
point: struct { x, y };        named type
point2: struct { x, y };       also fine (structural: same field names+types)
p: point { 3, 4 };             positional initializer
p.x                            field read
p.x :: 7                       field write
q: p;                          by-value copy (independent)
```

- Fields are positionally typed by their initializers (Int/Float/String/
  Bool/nested struct). A field cannot be a list.
- Field type-checking uses the initializer types; later writes must match
  (joined).
- Structs are plain C structs: pass by value to functions and return by
  value. No methods, no inheritance (per the deviations section).
- Errors: unknown struct, unknown field, wrong initializer count.

## Control flow

- `break;` and `continue;` inside `for`/`while` (compile error outside a
  loop).
- `elif` chains: `if (c) > ... > elif (c2) > ... > else > ... >;` desugars
  to nested IfStmts; the body-closing `>` before `elif`/`else` is consumed
  by the block parser.
- `switch (x) { case 1: > ... >; case 2: > ... >; };` compiles to a C
  switch (subject cast to long long for Int); case values must match the
  subject type; each body gets an automatic `break`.

## Function values

Functions are values: passing a function name as an argument gives the
parameter a function-pointer type (`poet_fn_<target>` typedef). Calling a
Func-typed parameter compiles to `(*p)(...)`; the call is checked against
the referenced function's signature (arity at the call site, and the
passed function must exist). This enables map/filter style helpers written
in Poet itself (see examples/mapfilter.poet). Functions may also return
dynamic lists (a deep copy of the header).

## Namespaced modules

```text
use "shapes.poet" as sh;      namespaced import
sh.square(9)                  dotted call -> mangled sh__square
pub square: x > ... >;        exported
secret: x > ... >;            private (calling sh.secret is a compile error)
```

Every top-level decl of a namespaced module is renamed `alias__name`
(mangling); only `pub`-marked decls are reachable through the namespace.

## Result-style errors

No exceptions; value-or-error convention (keeps the no-GC model):

```text
divide: a, b >
  if (b == 0, fail("divide by zero") : ok(a / b));
>;
r: divide(10, 2);
if (is_ok(r)) > log(unwrap(r)); > else > log(err_of(r)); >;
```

- `ok(v)` -> Result with the value; `fail(msg)` -> Result with the message.
- `is_ok(r)` -> Bool; `err_of(r)` -> the message; `unwrap(r)` -> the value
  or a runtime abort: `unwrap of a failed result: <msg>` (exit 1).
- All five are pure builtins. A Result cannot join with non-Result types.

## C keyword escaping

Poet has no reserved words beyond the frozen control set, so a program may
name a function `double` or `switch`. Any identifier that collides with a
C keyword is emitted as `poet_<name>` (uniform for functions, variables,
parameters, and call sites).

## Strings

Strings are C literals plus a linear scratch buffer for concatenation.
Built-ins (all pure):

| Call                | Meaning                                        |
|---------------------|------------------------------------------------|
| `len(s)`            | string length                                  |
| `find(s, sub)`      | index of first occurrence, or -1               |
| `slice(s, a, b)`    | substring [a, b) into the scratch buffer       |
| `str(x)`            | value to string                                |

Comparison operators (`==`, `!=`, `<`, `<=`, `>`, `>=`) on two strings
compile to `strcmp`. Concatenation stays `s + t`. Clamped slice bounds
(start<0 clamps to 0; end beyond length clamps to length).

## Indexing

`nums[i]` reads element `i` (compile-time bounds check when the index is a
constant AND the list is fixed-size: consts and `x!:` statics; runtime check
otherwise: `poet_dyn_get_*` / `poet_at`). `nums[i] :: v;` writes element `i`
(bounded-checked via `poet_dyn_set_*` on dynamic lists). A compile-time
out-of-bounds constant index into a fixed-size list is a semantic error.

## Dynamic lists

Every non-static, non-const list is a dynamic growable list backed by a
heap buffer. It is a C struct `{ len, cap, data }` (one header type per
element kind: `poet_li` Int, `poet_lf` Float, `poet_ls` String).

- `nums: ();` empty list, grows as needed; `nums: (a, b, c);` sized from
  the literal.
- `push(nums, v)` appends (amortized O(1), capacity doubling from 4).
- `pop(nums)` removes and returns the last element (empty list -> runtime
  error).
- `insert(nums, i, v)` inserts at index i (0..len; else runtime error).
- `remove(nums, i)` removes and returns element i (bounds-checked).
- `len(nums)` is the current length (O(1) header read).
- `a :: b;` between two lists deep-copies (independent buffers; a later
  `push(copy, ...)` does not affect the source).
- Assignment `nums[i] :: v` is bounds-checked.

Ownership stays deterministic: buffers are malloc'd and never freed (the
program is a short-lived gaming routine; exit frees everything), no GC,
no destructors. Header structs are stack values; only `data` is heap.

Restrictions (all compile-time errors):
- `push`/`insert` into a `const` list, a static (`x!:`) list (fixed-size
  array), or a list parameter (a fixed-size `(ptr, len)` view).
- `push`/`pop`/`insert`/`remove` are impure builtins: a `pure` function
  cannot call them (but may build a local list only outside `pure`).
- A non-list value cannot be assigned to a list variable and vice versa.

A list passed to a function passes `(data, len)` - the callee sees a
fixed-size view; mutations inside the callee are rejected at compile time.

## Dependency graph and constants

- Edges from every top-level initializer; cycles (including self-cycles)
  are rejected: `cyclic dependency: a -> b -> a`.
- **Const consistency**: every transitive dependency of a `const` must be a
  const. `const c: x;` with `x: 1;` is rejected.
- Constants are evaluated in topological order at compile time; a `pure`
  function may appear in a const initializer.

## Purity

`pure f: ... >` is opt-in and checked. A pure function body may not call
`log`/`range` or any non-pure function, may not read non-const top-level
variables, and may not assign external variables. `len` and `str` are
pure. A pure function may be called from a const initializer.

## Built-ins

| Builtin              | Semantics                                       |
|----------------------|-------------------------------------------------|
| `log(x)`             | prints value + newline (impure)                 |
| `range(a, b)`        | for-in iterator a..b-1                          |
| `len(list)`          | element count (pure)                            |
| `str(x)`             | Int/Float/Bool/String to String (pure)          |

## Error model

All diagnostics carry `file:line:col` and a stable `[kind]` tag. Compilation
fails with exit code 2; the generated C reports `runtime error: <meaning>`
on stderr and exits with code 1. Runtime checks: division by zero,
out-of-bounds indexing, string scratch-buffer overflow.

## 128-bit integers

Int is `__int128`. Printing uses a custom `poet_log_i128` (printf has no
128-bit format on MSVC). Division/modulo use `poet_div_ll`/`poet_mod_ll`:
the 64-bit fast path when both operands fit, else a portable
restoring-division loop (clang's `__divti3` is unavailable under the
MSVC-compatible lld linker). `fib(100)` = 354224848179261915075 is a
golden test.

## Poem front-end

`python poem.py <file.poem> --emit-std` translates the `defs` keyword
syntax to a Poet program on stdout (write it to a file and compile).

Mapping (frozen):
- bracketed words and bare words: non-keyword content words become Poet
  variables; function words (`and`, `cause`, `so`, `but`, `just`, `like`,
  `when`) are connectors, not variables.
- `Roses [are] red` / `Sky [is] blue` -> assignments (red=1, blue=2,
  from the defs color rows); `[few]` -> 3, `[one]` -> 1 (from defs).
- `Who are you (5, 56)?` -> `You are number 61.` (sum, the defs
  execution-call example).
- `Who are you?` -> identity query on the subject variable.
- `I think of [them] [all]` -> count printout (`them` = 3 from poem_std.poet).
- `[what] [do] I [do]?` -> reflexive printout (`i_do`).
- All logs are deferred to the end of the program so the final values print.

poem_std.poet holds the shared poem state (`them`, `i_do`) and is imported
by every translated poem.

## Build

- `Makefile` with `CC ?= clang`. `g++` on this machine is the GNU Arm
  Embedded Toolchain 10.2.1 (cross-compiler, cannot build native Windows
  executables); clang 22.1.7 (`x86_64-pc-windows-msvc`) is the native
  toolchain. Documented substitution for the wish-list's g++.
- `make test` / `make verify`: full golden suite.
- `make all`: build every example.
- `make clean`.

## Tests

`tests/run_tests.py`:

- 18 golden programs (byte-for-byte stdout): hello, fib(56), fib(100),
  factorial(10), consts, lists/indexing, strings, str(), classpath
  imports, const-ref params, dynamic lists, structs, string built-ins,
  break/continue loops, elif+switch, function values, map/filter, Result.
- 22 error cases (exit 2, located diagnostic): type error, const on
  variable, cyclic consts, impure pure-fn, duplicate declaration,
  undefined variable/function, const-list index OOB, const-ref element
  write, push into static/const/param lists, push in a pure function,
  list-to-non-list assignment, struct field/count/unknown errors,
  string type errors, break/continue outside a loop, switch case-type
  mismatch, unknown function passed as value, wrong arity through a
  function param, private (non-pub) namespace member.
- 6 runtime cases (exit 1): division by zero, index OOB (variable and
  constant index), pop from empty list, remove out of bounds, unwrap of
  a failed result.
- 2 poem front-end cases.

## Deviations from Poet.md

- **g++ -> clang**: the installed g++ is the ARM embedded cross-toolchain.
- **`x;` allowed as a bare declaration**: only at top level or as an
  implicit return; elsewhere a bare repeat is a no-op.
- **No-reserved-keywords claim**: the control keywords (`use`, `const`,
  `pure`, `if`, `else`, `for`, `in`, `while`, `true`, `false`) are
  reserved; every word in the `defs` table is a valid identifier.
- **`d x:();` variable-as-type**: not implemented (ambiguous, unused in
  the functional examples).
- **Class declaration sketch in Poet.md**: not implemented; free
  functions cover the gaming-routine examples.
- **`d:(a, b, ..n);` sketch**: lists are dynamic now; `()` is the empty
  list, `(a, b, c)` an initialized one. No spread syntax.
- **Top-level re-assignment `x: v;` twice**: legal (second is an
  assignment), required by the poem front-end output.
- **No free()**: dynamic list buffers are never freed explicitly; program
  exit reclaims them. This keeps the no-GC, no-destructor model.
