# Poet

A small, thread-safe compiled programming language. Poet programs
compile to portable C, then to a native executable. No garbage
collector, no data races (parallelism is proven safe at compile time),
no dependencies beyond a C compiler and Python 3.

```text
fib: n >
  a: 0;
  b: 1;
  for: i in range(0, n) >
    temp: a;
    a: b;
    b: temp + b;
  >;
  a;
>;
log(fib(100));
```

```text
$ python poet.py run examples/fib100.poet
354224848179261915075
```

> **Read the story:** [Creating Poet: a language that compiles parallel code to plain C](https://omodaka9375.github.io/portfolio/#/blog/creating-poet-language-that-compiles-to-plain-c) - how the language was built, the arena race that only failed 2 runs in 150, and the libc trap that no local definition can fix.

**Full documentation:** [the docs site](https://omodaka9375.github.io/poet/) - language tour, parallel kernels, embedding, and an examples gallery.

## Quick start

Requirements: Python 3.8+ and a C compiler (clang by default; see
[Toolchain](#toolchain)).

```bash
# build every example into a native executable
make all

# run the whole verification suite (goldens + diagnostics + formatter + LSP)
make test

# compile and run a single program
python poet.py run examples/hello.poet
```

`python poet.py run file.poet` compiles to C, builds with clang, executes,
and prints the output. Use `compile` instead of `run` to only build, `-o name`
to pick the executable name, and `check` to type-check without generating
code:

```bash
python poet.py compile examples/hello.poet
python poet.py check examples/hello.poet
python poet.py compile big.poet --run
```

Compile errors carry a stable code, a caret on the offending source line, and
a fix hint, e.g. `error: [P0520] nested list literals are not supported`. See
[diagnostics.py](diagnostics.py) for the full code table.

## Tooling

```bash
make fmt          # canonicalize the examples (token-preserving)
make bench        # Poet vs handwritten C, same flags: identical output, <=2x
make fuzz         # fuzz acceptance batch
make fuzz FUZZN=10000   # the full 10k robustness run

# parallel kernels vs sequential loops: output-identical, prints speedups
python tools/bench_par.py
```

A minimal language server (diagnostics, go-to-definition, hover) ships in
`tools/poetlsp.py`; point any LSP client at `python tools/poetlsp.py` with
`fileTypes: ["poet"]`.

## The language

### Variables

Types are inferred; `x: value;` declares, `x :: value;` assigns.

```text
x: 42;               Int
pi: 3.14;            Float
name: "Poet";        String
flag: true;          Bool
y;                   bare declaration, typed by its first use
```

### Control flow

```text
if (a < b) >
  log("less");
> elif (a == b) >
  log("equal");
> else >
  log("more");
>;

for: i in range(0, 10) >
  if (i == 3) >
    break;
  >;
  log(i);
>;

switch (n) {
  case 1: > log("one"); >;
  case 2: > log("two"); >;
};
```

### Functions

```text
twice: x >
  x * 2;
>;

log(twice(21));      42
```

Functions are inferred, order-free, and may be marked `pure`:

```text
pure square: x >
  x * x;
>;
```

A pure function may not call impure code (like `log`), read non-const
globals, or assign globals. Pure functions can run at compile time inside
constant expressions.

### Function values

Functions are values. Pass one as an argument and call it through the
parameter:

```text
apply: f, v >
  f(v);
>;

log(apply(twice, 5));     10
```

See `examples/mapfilter.poet` for `map` and `filter` written in Poet itself.

### Lists

Lists grow dynamically (`push`, `pop`, `insert`, `remove`) or stay
fixed-size (constants and `x!:` statics).

```text
nums: ();            empty, grows as needed
push(nums, 10);
push(nums, 20);
log(len(nums));      2
log(nums[1]);        20
nums[0] :: 99;       element assignment (bounds-checked)
copy: nums;          deep copy, independent afterwards
```

### Structs

```text
point: struct { x, y };
p: point { 3, 4 };
p.x :: 7;
q: p;                by-value copy
dist(p, q)           structs pass and return by value
```

### Strings

```text
s: "Hello World";
len(s)               11
find(s, "World")     6, or -1 when absent
slice(s, 0, 5)       "Hello"
s + "!"              concatenation
s == "Hello World"   true (strcmp)
```

### Errors without exceptions

Fallible code returns a Result; the caller checks or unwraps it.

```text
divide: a, b >
  if (b == 0, fail("divide by zero") : ok(a / b));
>;

r: divide(10, 2);
if (is_ok(r)) >
  log(unwrap(r));     5
> else >
  log(err_of(r));
>;
```

`unwrap` on a failed Result aborts with a clear message.

### Threads

Poet runs pure functions in parallel. The compiler proves the safety rules
before any code is generated; the runtime never needs locks.

```text
pure square: x >
  x * x;
>;

pure add: a, b >
  a + b;
>;

pure isBig: x >
  x > 3;
>;

nums: (1, 2, 3, 4, 5);

squares: pmap(square, nums);
total: preduce(add, squares);
big: pfilter(isBig, nums);
log(squares[4]);
log(total);
log(big[0]);
```

`spawn`/`join` run any function on its own thread:

```text
task: n >
  s: pmap(square, n);
  s[0] + s[1];
>;

jobs: (1, 2, 3, 4, 5);
h: spawn task(jobs);
r: join(h);
log(r);
```

All of it is checked at compile time:

- kernels take `pure` functions only (`[P1207]`),
- a spawned task may not read or write globals (`[P1204]`), and receives
  deep-copied arguments, so tasks cannot race,
- `pmap`/`preduce`/`pfilter` results are identical to their sequential
  equivalents; the parallel benchmark asserts it.

Kernels run on a persistent worker pool (no per-call thread creation);
small lists run inline. The benchmark suite measures both a trivial and a
heavy kernel: the heavy kernel reaches 4.7x over the sequential loop.

Kernel element and result types may differ: an `Int` list can map to
`Float` results, a struct list to a scalar field, and a scalar list to
struct results. `preduce` folds the other way: a struct list into a
scalar sum (or an annotated struct accumulator), seeded with the
accumulator type's zero and run on the calling thread. Struct field
types are inferred from the literals that initialize them, and string
results are arena-copied for you.

```text
point: struct { x, y };

pure mk: x >
  q: point { x, x * 3 };
  q;
>;

m: pmap(mk, (2, 3));
log(m[1].y);         9
```

### Math builtins

`sqrt exp ln pow abs floor ceil round min max` are pure and usable inside
kernels and spawned tasks. `abs`/`min`/`max` keep `Int` arguments as `Int`.

```text
pure root: x >
  sqrt(x);
>;

vals: (4.0, 9.0, 16.0);
r: pmap(root, vals);
log(r[1]);           3
```

### Embedding: `--abi`, `extern`, `--no-threads`

Poet compiles to plain C, so it links into anything. Three flags cover the
host sides:

- **`--abi`** emits `<name>.h` plus an object file: one C prototype per
  `pub` function. Parameter annotations pin the types (`pub square:
  x: Int > x * x >;`); `Int` maps to `__int128` (64-bit gcc/clang), `Float`
  to `double`, `String` to `const char*` (arena-owned, valid until
  `poet_reset()`).
- **`extern name: Ret(Types);`** declares a symbol the host provides;
  calls compile to `poet_ext_name(...)` and the host links it. Externs are
  never `pure`.
- **`--no-threads`** builds the single-threaded runtime (`-DPOET_NO_THREADS`):
  spawn runs synchronously, kernels drain slices on the calling thread.
  Same generated code, no thread API in the preprocessed output - the
  WebAssembly path.

```text
// mathlib.poet
pub square: x: Int >
  x * x;
>;
```

```text
python poet.py compile mathlib.poet --abi
clang app.c mathlib.o -o app
```

### WebAssembly

`--no-threads` output compiles with emscripten and runs in node or the
browser; the wasm result is byte-identical to the native build, and the
`--abi` header works on the wasm side too (the host provides `extern`
symbols the same way).

```text
python poet.py compile app.poet --no-threads --keep-c -o app.exe
emcc app.c -DPOET_NO_THREADS -o app.js -sEXIT_RUNTIME=1 -sALLOW_MEMORY_GROWTH=1
node app.js
```

`tests/wasm_test.py` asserts native-vs-wasm output identity and the ABI
calls in wasm (skipped when `build/emsdk` is not installed). `Int` maps
to wasm's native `i128`; no 64-bit fallback is needed.

A ready-made browser demo lives in [`demo/`](demo/): `python
demo/build.py` (needs emsdk at `build/emsdk`) compiles the parallel
kernel example into a single self-contained `poet_demo.js` - wasm
inlined, no server, no fetch - and `demo/index.html` shows the output
in the page. Open it straight from disk or serve it from anywhere.

This site also has a [playground](play.html) with four prebuilt
programs that run right in the browser - `docs/play/*.poet` are the
sources, `python docs/build_play.py` rebuilds the wasm.

### Constants

```text
const z: 2 * 3;      folded at compile time
log(z);              6, baked into the binary
```

Constants may use pure functions. Cycles and constants that depend on
non-constants are compile errors.

### Modules

```text
use "shapes.poet" as sh;
sh.square(9);        81
```

Inside the module, `pub` marks what is exported. Private members cannot be
reached through the namespace.

### The poem front-end

`poem.py` translates a keyword-poetry syntax into Poet. Words in
`[brackets]` are the program: each maps to a definition in
`poem_std.poet` (the standard library, emitted alongside with
`--emit-std`). The rest is comment - the poem itself.

```text
[Who] [are] You?

Roses [are] red,
Sky [is] blue.
```

```text
python poem.py examples/poem.poem --emit-std > poem_out.poet
python poet.py --classpath . run poem_out.poet
3
1
I think of 3 all
what do I do: 0
You are 0
```

`poem_std.poet` holds the definitions the brackets expand to - plain
Poet functions and data, inspectable and editable. The front-end is a
demonstration that Poet's module system is enough to host another
surface syntax in userland: the translator is 200 lines, emits Poet,
and needs no compiler changes.

## What makes it different

- **Compiled, not interpreted.** Every program becomes a native executable.
- **No GC, no destructors.** Scalars and structs live on the stack; list
  buffers are bump-allocated from an arena and reclaimed at exit.
- **128-bit integers.** `Int` is `__int128`; `fib(100)` fits.
- **Compile-time safety.** Const consistency, dependency-cycle detection,
  purity checking, bounds checks on fixed-size lists, and full structural
  type inference all run before any code is generated.
- **Result errors, not exceptions.** Failure is a value.
- **Parallel, race-free kernels.** `pmap`/`preduce`/`pfilter` run pure
  functions on a persistent worker pool; spawned tasks get deep-copied
  arguments and no global access, so there are no data races by
  construction.

### Every claim has a demo

Each safety claim above is backed by a runnable program in `bench/`, not
prose:

- `bench/embed_host.c` - the embeddable story: a host re-runs the Poet
  program 3000 times. Without `poet_reset()` the arena grows (61 blocks);
  with it, memory stays flat (0 blocks). `python tests/embed_test.py`
  asserts it.
- `bench/spawn_demo.poet` - the per-task arena: one run spawns 2000
  tasks, each building its own 200-element list; the task-internal
  buffers are reclaimed as each task ends, so the global arena stays
  flat. `python tests/spawn_arena_test.py` asserts it.
- `bench/big_strings.poet` - the string story: doubles a string from 10
  bytes to 10MB (the old fixed 1MB scratch buffer died at ~1MB).
  `python tests/strings_test.py` asserts it, plus a spawn returning a
  list of strings.

- `bench/attack1b_write_shared.poet` - a kernel trying to write a global
  list through an index. The compiler rejects it with `[P0900]` before any
  code is generated. This used to be a silent data race; the rejection is
  the language's headline property.
- `bench/attack3_alias_two_tasks.poet` - one list into two spawned tasks;
  `push` on the parameter is rejected (`[P0512]`, list params are
  fixed-size views).
- `bench/probe_spawn_global.poet` - a spawned task reading a global;
  rejected (`[P1204]`).
- `bench/par_heavy_seq.poet` / `bench/par_heavy_pmap.poet` - the hash-mix
  benchmark: sequential vs `pmap`+`preduce`, identical output, ~4.7x.
  `python tools/bench_par.py` re-proves it with an output-equality check.
- `bench/go_heavy.go` - the same kernel in Go: 64-bit `int` wraps the
  result Poet's 128-bit `Int` keeps, and Go compiles the racy analogue of
  attack1b silently (its race detector is an opt-in runtime flag).

## Project layout

```text
poet.py               the compiler (lexer, LL(1) parser, analyzer, C codegen)
diagnostics.py        stable Pnnnn diagnostic-code table (frozen contract)
poem.py               poem-to-Poet front-end translator
examples/             runnable example programs (the test suite's goldens)
lib/                  importable modules used by the examples
bench/                benchmark (Poet program + handwritten-C baseline)
tools/                poetfmt.py (formatter), poetlsp.py (LSP server),
                      fuzz.py (fuzz harness), check_codes.py (code coverage),
                      bench.py (seq benchmark), bench_par.py (parallel
                      benchmark)
tests/                run_tests.py (goldens), diag_cases.py (one program per
                      diagnostic code), assign_cases.py (assignment-typing
                      conformance), fmt_test.py (formatter conformance),
                      lsp_test.py (language-server smoke test)
DESIGN.md             the frozen language specification and deviations
Poet.md               the original design document
defs                  the original keyword table
```

## Toolchain

`make` drives `clang` by default. If you have a native `gcc`/`g++`, use
`make CC=g++`. The default was chosen because the `g++` on this machine is
the GNU Arm Embedded cross-compiler, which cannot build Windows
executables.

Generated C files land next to their `.poet` sources; `make clean`
removes executables and C artifacts.

## License

MIT.
