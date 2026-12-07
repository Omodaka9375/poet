# Poet

A small, thread-safe compiled language. Poet programs compile to
portable C, then to a native executable - or to WebAssembly for the
browser. No garbage collector, no data races, no dependencies beyond a
C compiler and Python 3.

```text
pure half: x >
  x / 2;
>;

halved: pmap(half, temps);
```

One line maps a list over a pure kernel across a persistent worker
pool - sliced, allocated, and copied correctly by the compiler. On the
benchmark workload that runs 6-7x faster than the sequential loop.

## Documentation

| page | contents |
|------|----------|
| [Quick start](quickstart.md) | install, first program, the CLI |
| [Language tour](tour.md) | variables, functions, control flow, structs, lists, strings, results, modules |
| [Parallel kernels](parallel.md) | spawn/join, pmap, pfilter, preduce - including mixed types |
| [Embedding](embedding.md) | the C ABI: `pub` headers, `extern` host functions |
| [WebAssembly](wasm.md) | the browser demo, single-file wasm |
| [The poem front-end](frontend.md) | a userland surface syntax |
| [Examples gallery](examples.md) | every runnable example in the repo |
| [Playground](play.html) | run compiled Poet in your browser |

## The language in one screen

```text
point: struct { x, y };

pure dist: a, b >
  dx: a.x - b.x;
  dy: a.y - b.y;
  sqrt(dx*dx + dy*dy);
>;

pts: (point { 0, 0 }, point { 3, 4 });
log(pmap(dist, pts)[1]);        // 5
```

Types are inferred - no annotations on ordinary code. `pub` functions
with annotated parameters compile to C headers; `extern` declares
symbols the host provides. The whole compiler is one Python file
(`poet.py`) that emits one C file.

## Repository

- [README](https://github.com/Omodaka9375/poet) - benchmarks, toolchain, CLI
- [blog: creating Poet](https://omodaka9375.github.io/portfolio/#/blog/creating-poet-language-that-compiles-to-plain-c)
- MIT licensed, v0.1.0
