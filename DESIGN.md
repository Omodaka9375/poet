# Poet - Design

Status: design freeze for the working implementation. The `Poet.md`
wish-list and `defs` keywords table are the source of truth for the *idea*.
Where this document makes a concrete choice that the wish-list leaves open,
it is listed under "Deviations".

## What Poet is

A small, general-purpose *compiled* language. Program is compiled to C
and built natively. No GC. Deterministic memory ownership. Race-free
parallelism: pure `pmap`/`preduce`/`pfilter` kernels and isolated
`spawn`/`join` tasks, all checked at compile time and emitted as
portable C (Win32 threads or pthreads).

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
program      := (import_stmt | pub_decl | statement)* EOF
import_stmt  := 'use' STRING ('as' IDENT)? ';'
pub_decl     := 'pub' (var_decl | const_decl | func_decl | struct_decl)
decl         := const_decl | var_decl | func_decl | struct_decl
const_decl   := 'const' IDENT ':' expr ';'
var_decl     := IDENT ('!')? ':' expr ';'       # '!' = static (x!:), also
             | IDENT ('!')? ';'                 # bare decl 'x;' / 'x!;'
func_decl    := 'pure'? IDENT ':' (param (',' param)*)? '>' block '>;'
param        := 'const'? IDENT
struct_decl  := 'struct' IDENT '{' IDENT (',' IDENT)* '}' ';'
             | IDENT ':' 'struct' '{' IDENT (',' IDENT)* '}' ';'
block        := statement* '>;'                 # inside a function body a
                                               # '> expr;' return also closes it
statement    := var_decl | const_decl | func_decl | struct_decl
             | if_stmt | for_stmt | while_stmt | switch_stmt
             | break_stmt | continue_stmt | return_stmt | expr_stmt
if_stmt      := 'if' '(' expr ')' '>' block ('elif' '(' expr ')' '>' block)*
                   ('else' '>' block)? '>'  # the '>';' comes from the blocks
for_stmt     := 'for' ':'? IDENT 'in' expr '>' block
while_stmt   := 'while' ':'? '(' expr ')' '>' block
switch_stmt  := 'switch' '(' expr ')' '{' case* '}' ';'
case         := 'case' expr ':' '>' statement* '>;'   # implicit break per body
break_stmt   := 'break' ';'
continue_stmt := 'continue' ';'
return_stmt  := '>' expr ';'
expr_stmt    := expr ';'
expr         := assignment
assignment   := logical_or ('::' assignment)?
logical_or   := logical_and ('||' logical_and)*
logical_and  := compare ('&&' compare)*
compare      := additive (('=='|'!='|'<'|'<='|'>'|'>=') additive)?
additive     := multiplicative (('+'|'-') multiplicative)*
multiplicative := unary (('*'|'/'|'%') unary)*
unary        := ('!'|'-'|'+') unary | postfix
postfix      := primary ( '(' args? ')' | '[' expr ']' | '.' IDENT )*
primary      := INT | FLOAT | STRING | 'true' | 'false'
             | IDENT                              # variable or function name
             | IDENT '{' expr (',' expr)* '}'     # struct initializer
             | '(' expr ')'                       # grouped expression
             | '(' (expr (',' expr)*)? ')'        # list literal / empty list
             | 'if' '(' expr ',' expr ':' expr ')' # ternary (depth-1 comma)
             | 'struct' '{' IDENT (',' IDENT)* '}' # inline struct type
args         := expr (',' expr)*
```

Key disambiguations:

- The `for` header expression stops at `>`: `range(0, n) >` cannot be read
  as "greater than" there.
- The ternary `if (cond, then : else)` is chosen by scanning the
  parenthesized contents for a depth-1 comma before parsing.
- `f: x >` (function) vs `x: 1;` (variable) is decided by a two-token peek:
  after `IDENT ':'` a parameter list ending in `>` is a function.
- `x: struct { a, b };` vs `x: expr;` is decided by a one-token peek after
  the `:`; `struct` there means an inline struct-type declaration.
- `p { 1, 2 }` is a struct initializer only in the primary position (a bare
  `IDENT '{'`); blocks never start with a bare identifier followed by `{`.
- `>` terminates a block and `>;` closes it; a top-level `> expr ;` in a
  function body is a return (the doc's `> a;` form).
- A trailing bare `x;` statement in a function body is an implicit
  `return x;` (the doc's `f: x >> x` prototype intent).
- In `use "mod" as m;`, `as` is a soft keyword: it is only consumed after
  a string literal, so `as` stays usable as an identifier elsewhere.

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

The reserved control set is exactly the lexer's keyword table: `use`,
`const`, `pure`, `if`, `else`, `elif`, `for`, `in`, `while`, `switch`,
`case`, `break`, `continue`, `struct`, `pub`, `true`, `false` (`as` is soft,
see disambiguations). Every other word is a valid identifier, so a program
may name a function `double` or `default`. Any identifier that collides with
a **C** keyword is emitted as `poet_<name>` (uniform for functions,
variables, parameters, and call sites).

## Strings

Strings are immutable values built in a thread-local scratch pool that

grows in malloc'd blocks (no fixed cap; bench/big_strings.poet builds a
10MB string). The pool is reclaimed at `poet_reset()`, when a task ends,
and after every worker task, so long-lived hosts and spawn loops stay
flat. Built-ins (all pure):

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

Ownership stays deterministic: buffers are bump-allocated from an arena
and never freed during a run (exit reclaims everything; no GC, no
destructors). Header structs are stack values; only `data` is heap.
Spawned tasks get a per-task arena that is reclaimed when the task ends,
so loops that spawn tasks do not grow memory (bench/spawn_demo.poet);
spawn arguments and results are copied to the global arena, which lives
until the host resets. The program body is a re-runnable entry point
`poet_run()`, and `poet_reset()` frees the global arena at once, so a
long-lived host can re-run the program any number of times with flat
memory (bench/embed_host.c; define `POET_NO_MAIN` to link without a
main).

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
variables (directly or through an index/field access), and may not assign
external variables (including `g[i] :: ...` targets). `len` and `str` are
pure. A pure function may be called from a const initializer.

## Built-ins

| Builtin              | Semantics                                       |
|----------------------|-------------------------------------------------|
| `log(x)`             | prints value + newline (impure)                 |
| `range(a, b)`        | for-in iterator a..b-1                          |
| `len(list)`          | element count (pure)                            |
| `str(x)`             | Int/Float/Bool/String to String (pure)          |
| `spawn f(a, b)`      | run `f` on its own thread with deep-copied args |
| `join(h)`            | wait for a spawned task, return its result      |
| `pmap(f, list)`      | pure `f` over a list in parallel, new list      |
| `preduce(f, list)`   | fold a list with a pure two-arg function        |
| `pfilter(f, list)`   | keep elements where a pure Bool predicate holds |

## Concurrency: threads without races

Poet programs can use threads without locks. The design is the Erlang
trick on a C backend: no shared mutable state, so no data races are
possible, and the compiler enforces the rules statically.

- `spawn f(args);` runs `f` on its own thread. Every argument is
  **deep-copied** at the spawn site: scalars by value, lists as their
  own fresh headers, strings as immutable pointers. The task never
  aliases the parent's memory.
- `h: spawn f(x); ... r: join(h);` - `join` blocks until the task
  finishes and yields its return value (Int, Float, Bool, String, or a
  whole list). A joinable task is represented as a `Handle` value.
- **Isolation rule** (`[P1204]`): a spawned function may not read or
  write a top-level variable. It sees only its deep-copied arguments
  and its own locals. This is checked at compile time.
- `pmap(f, nums)` / `preduce(f, nums)` / `pfilter(f, nums)` run **pure**
  functions in parallel (`[P1207]` if `f` is not pure). Purity was
  already checked by the language, so the runtime can run the kernel on
  any thread with no synchronization. `pmap` returns a new list;
  `preduce` folds to a single value (a two-phase tree reduce: G slices
  folded in parallel, then the G partials combined serially);
  `pfilter` keeps the elements where a Bool predicate holds (G slices
  filtered in parallel, then compacted in order).
- A **persistent worker pool** (POET_POOL_SIZE workers, started lazily
  on the first kernel call) executes every kernel slice, so repeated
  pmap/preduce/pfilter calls never pay thread creation again. Kernels
  below a size cutoff run inline (no pool round trip). Large kernels are
  cut into POET_BATCH_SLICES (4x the worker count) slices and posted to a
  shared batch: each worker claims the next unclaimed slice when it
  finishes, so uneven slice costs still load-balance.
- The string scratch pool is **thread-local**: each task has its own
  pool, so building string temporaries inside a task needs no locking
  and cannot exhaust the parent's pool. The pool grows without a fixed
  cap and is reclaimed when the task ends.

Currently `pmap`/`preduce`/`pfilter` support Int, Float, String and
**struct** lists with matching pure functions (`[P1210]`/`[P1215]`/
`[P1222]` otherwise); `pmap` takes a 1-argument kernel, `preduce` a
2-argument kernel, and `pfilter` a Bool-returning 1-argument predicate
(`P1211`/`P1213`/`P1218`). `spawn`/`join` support every type, including
lists and structs.

**Struct lists.** A list of structs gets its own storage type
(`poet_lst_<name>`, a `{ len, cap, data }` header over `poet_s_<name>`
elements) and a full helper block - `push`/`pop`/`insert`/`remove`/
`len`/indexing/deep-copy - generated per struct that is actually used as
a list element. Struct kernels pass the struct by value, so a
`pmap` kernel that builds a new struct with `p { v.x * 10, v.y * 10 };`
works with no aliasing between threads.

**pfilter.** `pfilter(f, nums)` runs a pure Bool predicate over the list
on one worker thread and returns a new list of the elements that kept.
The predicate must return Bool (`[P1220]`); the kernel result list is
built in the worker thread and handed back after it joins.

One subtlety a String result has: a kernel's strings are built in the
kernel thread's scratch pool. String results are therefore copied into
caller-lifetime (global-arena) memory inside the slice run, and the
worker's scratch is reclaimed after every pool task, so nothing handed
back points into worker memory.

## Error model

All diagnostics carry `file:line:col` and a stable `Pnnnn` code (see
`diagnostics.py`; codes are a frozen contract, assigned by an ordered pattern
table and covered by `tools/check_codes.py` + `tests/diag_cases.py`). A
diagnostic prints the source line with a caret and a fix hint:

```text
prog.poet:2:11: error: [P0520] nested list literals are not supported
  note: build the inner list separately, or use a list of structs
   2 | const b: (a, a);
                 ^
```

Compilation fails with exit code 2; the generated C reports `runtime error:
<meaning>` on stderr and exits with code 1. Runtime checks: division by zero,
out-of-bounds indexing, pop from empty list.

## Defined edge cases

Behaviors the earlier draft left open, now pinned down:

- **Int overflow**: `Int` is `__int128`; values that overflow 128 bits are
  undefined (wrapping is not guaranteed). Practical ceiling: ~1.7e38;
  `fib(100)` is a golden test. Division truncates toward zero, like C.
- **Division by zero**: compile-time `0` divisor or constant-folded zero ->
  compile error `[P0803]`; runtime zero -> `runtime error: division by zero`
  exit 1. `x % 0` the same.
- **Integer literal that does not fit Int**: rejected at lexing with a
  diagnostic (`[P0102]` family), not silently wrapped.
- **String mutation**: strings are immutable values; there is no in-place
  write. `+` builds a fresh buffer, `slice` copies, comparison is `strcmp`.
  No string can alias another string's buffer except through the shared
  thread-local scratch pool, which is reclaimed at reset, task end, and
  after each worker task.
- **Struct field type conflicts**: a field's type comes from its first
  initializer; a later write of a different type is `[P0418]`. Two structs
  with the same field names and types are the same type (structural).
- **Nested lists**: not supported anywhere (`[P0520]`); use lists of structs.
- **`len()` of a param list**: parameters are `(ptr, len)` views; `len` is
  the passed length, and element writes through them are rejected (`P0505`).
- **Empty list `()`**: length grows from 0 by `push`; `pop`/`remove` on it
  are runtime errors, not compile errors, because length is runtime state.
- **Function value type conflicts**: a parameter that receives different
  functions at different call sites takes the join if the signatures are
  compatible; otherwise `[P1013]`.
- **Unreachable code after `return`/`break`/`continue`**: allowed, no warning
  yet (candidate diagnostic).

## Fuzzing and robustness

`tools/fuzz.py` generates programs two ways (runtime templates with known
output, and grammar-random perturbation). Acceptance for any change:

```text
make fuzz                              # 1000 programs, 0 failures
make fuzz FUZZN=10000                  # the full acceptance batch
make fuzz-san FUZZN=1000               # same with ASan/UBSan requested
```

The harness compiles+runs in a thread pool (`POET_FUZZ_JOBS`, default 4);
10,000 programs take roughly 15-25 minutes on 8 workers on this host.

A run passes when every input yields either a working binary or a `Pnnnn`
diagnostic: no Python traceback, no `[internal]`, no binary that crashes
(exit > 1), no hang, and every program in the template table prints its
golden output. Sanitizer note: the LLVM 22 toolchain on this host has no
MSVC-compatible compiler-rt (link fails / ASan exes abort with
DLL-not-found), so the harness probes this first and falls back to
unsanitized with a printed note; sanitizer failures still count against
CI where the runtime is available.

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

## Known limitations

Tracked, not silently broken. None of these pass silently - each is caught
before a bad binary is produced:

- **Globals.** Every top-level variable (static or not) lives at file scope,
  so functions can read and write it. A non-static `x: value;` emits a
  file-scope `static` declaration and its initializer runs inside `main` in
  program order (a list literal is malloc-copied in place on each run, and a
  later `x: (1, 2, 3);` reassigns it the same way). Statics (`x!:`) and
  `const` are emitted as constants with no per-run init. `examples/globals.poet`
  is the regression test.
- **Assigning a non-list to a list variable** (and the reverse) is a clean
  `[Pnnnn]`: `x: (5);` after `x: (1, 2);` raises P0507 (P0400 via the
  redeclaration form), never broken C. Numeric widening is legal and the C
  declaration widens with it, so `x: 5; x: 1.5;` yields a double (`1.5`, not
  a truncated `1`). `tests/assign_cases.py` is the conformance suite for all
  four assignment shapes (`x: v;`, `x :: v;`, local and top-level).
- **`default`, `int`, `double`, `switch`, ... as identifiers.** These collide
  with **C** keywords and are escaped to `poet_<name>` everywhere the value
  is emitted (function names, variables, parameters, struct fields, statics,
  `x!:` lists, and all reference sites). `examples/cnames.poet` is the
  regression test. Poet's own reserved words (`switch`, `case`, `struct`,
  `pub`, `if`, ...) cannot be used as identifiers and are rejected at parse.

## Roadmap decisions (accept / reject)

The mission (top of this file) is a *small, compiled, no-GC language*
whose output is portable C, with race-free parallelism. A
generalization is admitted only if it keeps that true. The
three live roadmap candidates, decided:

**ACCEPT - string interpolation, LANDED.** `"...{expr}..."` desugars to a
right-leaning `str(expr) + "..."` concat tree: the lexer emits an `ISTRING`
token holding the raw inner text (escapes intact, one `{...}` hole tracked,
nesting `{`, `}`, `"` inside a hole rejected with P0103/P0104), the parser
re-lexes each hole through `parse_expression` and wraps non-string holes in
`str()`, the analyzer re-checks hole types after function-return inference
(strict pass: only Int/Float/String/Bool, P0108), and codegen emits the same
`poet_str_from_*`/`poet_str_concat` calls the `str()` builtin uses. Escape
extensions: `\{`, `\}`, `\$` prevent hole detection/format. Landing it also
fixed a real pre-existing runtime bug in the string scratch pool: emitters
advanced `poet_strbuf_len` WITHOUT reserving the terminating NUL, so any
append clobbered the previous string's NUL - every depth-3+ `+` chain
(`"a=" + str(n) + ", b=" + str(m)`, not just interpolation) printed garbage.
The pool now reserves `len + 1` per string (NUL included), and the bump
pointer is never reset: strings handed out stay valid for the program's
whole run (1 MB pool, overflow still aborts). Regression: `examples/interp`
golden includes a stored interpolated string read again after later appends.

**REJECT - closures.** Function values already exist as function pointers. A
closure needs a heap capture environment, i.e. an allocation with a lifetime
that is not just "malloc once, never free". That is an implicit GC, which the
design explicitly rules out, and it breaks the portable-C claim (no
nested-function lowering on the C toolchains in scope).
*Kill case:* if a routine ever needs captures, it is a struct holding the
captured fields plus a function - already expressible.

**REJECT - generics / interfaces for `List<T>`.** Lists are already one
homogeneous type per element kind (Int/Float/String), chosen by inference. A
generic `List<T>` or `T` parameter needs either monomorphization (which
Poet's global-inference model already does implicitly for the concrete kinds)
or `void*` + runtime type tags, which reintroduces dynamic dispatch and
unchecked casts that the type system currently forbids.
*Kill case:* there is no generic function to write; the only parameterized
helpers (map/filter) are typed by their call sites, and that inference is
enough. A `T` would let one program compile a list twice with no benefit.

The already-shipped generalizations (function values, namespaced modules,
Result errors, break/continue/elif/switch, dynamic lists, structs) cover the
corpus. Nothing else is on the language roadmap; the remaining work is
tooling quality.

## Build

- `Makefile` with `CC ?= clang`. `g++` on this machine is the GNU Arm
  Embedded Toolchain 10.2.1 (cross-compiler, cannot build native Windows
  executables); clang 22.1.7 (`x86_64-pc-windows-msvc`) is the native
  toolchain. Documented substitution for the wish-list's g++.
- `make test` / `make verify`: full suite, defined as the four suites below.
- `make all`: build every example.
- `make fuzz FUZZN=1000`: robustness acceptance run.
- `make bench`: Poet binary vs handwritten C baseline (`bench/`).
- `make fmt`: reformat examples in place (token-preserving).
- `make clean`.

## Tooling

- `tools/poet.py check <file>` is built into the compiler CLI (parse + analyze
  only, no codegen, no clang; exit 2 with the diagnostic).
- `tools/poetfmt.py` formats `.poet` files in place (`-w`); it refuses to
  write unless the reformatted source re-lexes to the identical token stream,
  so formatting is semantics-preserving by construction.
- `tools/poetlsp.py` is a stdio LSP server (diagnostics, go-to-definition,
  hover). Navigation works off the parse tree so it keeps working while the
  buffer has errors. Wiring: `command: ["python", "tools/poetlsp.py"]`,
  `fileTypes: ["poet"]`.
- `tools/bench.py` runs the benchmark against `bench/poet_sum_sq.c`.
- `tools/fuzz.py` is the fuzz harness.

## Tests

`make verify` runs four suites, all of which must pass:

1. `tests/run_tests.py` - the golden/error/runtime/poem suites below.
2. `tools/check_codes.py` - static diagnostic-code coverage: every `raise
   PoetError` resolves to a real code, and every code rule matches a message
   the compiler actually produces (no dead rules).
3. `tests/diag_cases.py` - one real program per code, asserting the emitted
   message, code, and caret location.
4. `tests/fmt_test.py` - formatter conformance: format is idempotent and the
   formatted program compiles and prints identically.
5. `tests/lsp_test.py` - LSP smoke test: diagnostics, definition, hover.

Plus the acceptance runs (not part of `make verify`): `make fuzz` (1000
programs) and `make bench`.

`tests/run_tests.py` itself covers:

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
  functions cover the struct-based examples.
- **`d:(a, b, ..n);` sketch**: lists are dynamic now; `()` is the empty
  list, `(a, b, c)` an initialized one. No spread syntax.
- **Top-level re-assignment `x: v;` twice**: legal (second is an
  assignment), required by the poem front-end output. Both `x: v;` and the
  `x :: v;` operator assign with the same type rule: the joined type of all
  values assigned to the variable is its declared type, numeric widening is
  allowed (`Int` -> `Float` makes the C variable a `double`), and any other
  kind change is a clean `[Pnnnn]` rather than broken C.
- **No free()**: dynamic list buffers are never freed explicitly; program
  exit reclaims them. This keeps the no-GC, no-destructor model.

## Embedding, ABI and single-thread builds (2026-12)

Three unlocks for hosts, WebAssembly and numeric work; none change the
race-free core.

**Pure math builtins.** `sqrt exp ln pow abs floor ceil round min max` are
pure (usable inside `pure` functions and parallel kernels). All are Float
except `abs`/`min`/`max`, which follow the argument (`Int` stays `Int`).
Backed by small runtime helpers (`poet_sqrt_f`, `poet_abs_i`, ...) so user
variables named `sqrt` or `exp` cannot shadow the calls.

**`--no-threads`.** Builds the same generated C with `-DPOET_NO_THREADS`:
spawn runs its task synchronously and kernels drain the slice batch on the
calling thread. Every runtime helper keeps its threaded signature, so
generated code is identical for both builds; the preprocessed output contains
no thread API at all (the WASM target). Spawn/return cells became static
structs passed into `poet_spawn_run`, which also removes a latent race where
a fast-starting task could write the return value before the spawn
expression assigned the handle pointer.

**`--abi` and `extern`.** Parameter annotations pin a parameter's type
independently of call sites: `pub square: x: Int > x * x >;` (Int, Float,
String, Bool). `poet.py compile lib.poet --abi` emits `lib.h` with one
prototype per `pub` scalar-typed function plus `lib.o` (built with
`-DPOET_NO_MAIN`); a 64-bit gcc/clang host includes the header, links the
object and calls the functions directly. `extern name: Ret(Types);`
declares a host-provided symbol: calls compile to `poet_ext_name(...)` and
the host links the implementation. Externs are never pure. New codes:
P1018 (math argument types), P0419 (bad annotation/extern types),
P1300 (ABI function needs scalar types). `extern` is now a reserved word.
