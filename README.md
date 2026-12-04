# Poet

A small compiled programming language for gaming routines. Poet programs
compile to C, then to a native executable. No garbage collector, no
dependencies beyond a C compiler and Python 3.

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

`defs` defines a keyword-poetry syntax. `poem.py` translates it to Poet:

```text
$ python poem.py examples/poem.poem --emit-std > poem_out.poet
$ python poet.py --classpath . run poem_out.poet
You are number 61
```

## What makes it different

- **Compiled, not interpreted.** Every program becomes a native executable.
- **No GC, no destructors.** Scalars and structs live on the stack; list
  buffers are heap-allocated and reclaimed at exit. Ownership is
  deterministic.
- **128-bit integers.** `Int` is `__int128`; `fib(100)` fits.
- **Compile-time safety.** Const consistency, dependency-cycle detection,
  purity checking, bounds checks on fixed-size lists, and full structural
  type inference all run before any code is generated.
- **Result errors, not exceptions.** Failure is a value.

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
                      bench.py (benchmark driver)
tests/                run_tests.py (goldens), diag_cases.py (one program per
                      diagnostic code), fmt_test.py (formatter conformance),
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
