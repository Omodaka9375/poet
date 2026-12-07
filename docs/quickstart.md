# Quick start

Requirements: Python 3.8+ and a C compiler (clang by default; set
`CC=gcc` to override).

## Your first program

`hello.poet`:

```text
log("Hello, World!");
```

```text
python poet.py run hello.poet
Hello, World!
```

`run` compiles to C, invokes the C compiler, executes the binary, and
prints its output. The intermediate C is well-formatted and readable -
`--keep-c` writes it next to the source if you want to inspect it.

## A real program

`fib.poet`:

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
python poet.py run fib.poet
354224848179261915075
```

That is a 128-bit integer, computed natively - no overflow, no big-int
library.

## The CLI

| command | what it does |
|---------|--------------|
| `python poet.py run app.poet` | compile + execute |
| `python poet.py compile app.poet` | compile to an executable |
| `python poet.py check app.poet` | type-check only, no output |
| `python poet.py fmt app.poet` | canonical formatting (in place) |
| `python poet.py compile app.poet --abi` | C header + object for `pub` functions |
| `python poet.py compile app.poet --no-threads` | single-threaded C (for wasm) |

Useful environment variables: `CC` (compiler), `POET_CFLAGS` (extra
flags, e.g. sanitizers).

## Project layout

A program is one `.poet` file. Larger programs use modules:

```text
use "math.poet";
log(square(9));
```

Module files are searched next to the importing file and via
`--classpath .`. See [the tour](tour.md#modules) for the details.

Next: [the language tour](tour.md).
