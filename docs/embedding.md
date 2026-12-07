# Embedding Poet in C hosts

Poet compiles to plain C, so it links into anything that has a C
compiler. Three flags cover every host side:

[Home](index.md) | [Tour](tour.md) | [Parallel](parallel.md) | [WASM](wasm.md)

## `pub` functions become a C header

Annotate a function's parameters and mark it `pub`:

```text
pub square: x: Int >
  x * x;
>;

pub scale: x: Float, k: Float >
  x * k;
>;

pub shout: s: String >
  s + "!";
>;
```

Full source: [examples/mathlib.poet](https://github.com/Omodaka9375/poet/blob/master/examples/mathlib.poet).

```text
python poet.py compile examples/mathlib.poet --abi
```

emits `mathlib.h` and `mathlib.o`:

```c
typedef __int128 poet_int;

__int128 square(__int128);
double scale(double, double);
const char* shout(const char*);
```

A C host includes the header, links the object, and calls:

```c
#include "mathlib.h"
#include <stdio.h>
#include <string.h>

int main(void) {
    if (square(7) != 49) return 1;
    if (scale(2.5, 4.0) != 10.0) return 1;
    if (strcmp(shout("hi"), "hi!") != 0) return 1;
    puts("ABI OK");
    return 0;
}
```

Rules:

- `Int` is a 128-bit integer: the host must be 64-bit gcc/clang.
- Returned strings live in Poet arena memory: valid until the next
  `poet_reset()`.
- Call `poet_run()` once first if the program has top-level statements.
- Un-annotated `pub` functions are rejected (P1300) - the header needs
  exact types.

## `extern` - the host provides symbols

Declare a symbol Poet should *call* instead of define:

```text
extern host_scale: Float(Float, Float);

pub apply: x: Float >
  host_scale(x, 2.0);
>;
```

Calls compile to `poet_ext_host_scale(...)`; the host links the
implementation. This is how a Poet module drives host callbacks
(logging, I/O, GUI events) with no wrapper layer.

## `--no-threads` - embed without threads

`python poet.py compile app.poet --no-threads` emits C with zero
thread API: kernels and tasks run sequentially, with an identical
helper ABI. This is the build for wasm, for `-DPOET_NO_THREADS`
embedded targets, and for hosts that forbid thread creation. Output is
identical to the threaded build.

## The toolchain flags

| flag | effect |
|------|--------|
| `--abi` | emit `<name>.h` + `.o` built with `-DPOET_NO_MAIN` |
| `--no-threads` | single-threaded C (wasm/embedded) |
| `--keep-c` | keep the generated C next to the source |
| `-o PATH` | output path |

The generated C compiles with clang (Windows), gcc (Linux), and
emscripten (wasm) - CI covers the first two.
