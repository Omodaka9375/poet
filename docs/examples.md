# Examples gallery

Every file in [`examples/`](https://github.com/Omodaka9375/poet/tree/master/examples)
runs as part of the golden suite - the outputs in these docs are those
exact outputs. Run any of them with:

```text
python poet.py run examples/<name>.poet
```

[Home](index.md)

## Basics

| example | shows |
|---------|-------|
| `hello.poet` | the smallest program |
| `fib.poet`, `fib100.poet` | recursion vs iteration; 128-bit integers |
| `factorial.poet` | loops and big numbers |
| `consts.poet` | compile-time `const` evaluation |
| `constref.poet` | constants referencing constants |
| `lists.poet`, `dynlist.poet` | list literals, push/pop/insert/remove |
| `index.poet` | indexing and bounds checks |

## Text and structs

| example | shows |
|---------|-------|
| `strings.poet`, `strings2.poet` | `len`, `find`, `slice`, comparisons |
| `interp.poet` | string interpolation with expressions |
| `struct1.poet` | structs, field writes, value copies |
| `cnames.poet` | identifiers that collide with C keywords |
| `result.poet` | `ok`/`fail` results and unwrapping |

## Control flow

| example | shows |
|---------|-------|
| `loops.poet` | `for`, `while`, `break`, `continue`, `switch` |
| `elif1.poet` | if/elif/else chains |
| `fnval.poet` | functions as first-class values |

## Parallelism

| example | shows |
|---------|-------|
| `threads1..5.poet` | spawn/join, handles, task arenas |
| `kernels.poet` | pmap/pfilter/preduce over push-built lists |
| `sieve.poet` | parallel prime filter |
| `stmaps.poet` | mixed-type pmap: Int->struct, struct->Int, Int->string |
| `stred.poet` | mixed preduce: struct list folded to scalars/strings |
| `gradeavg.poet` | a classroom-stats program using every kernel direction |

## Integration

| example | shows |
|---------|-------|
| `imports.poet` + `lib/math.poet` | modules |
| `ns.poet` + `shapes.poet` | namespaced imports (`use ... as ...`, `pub`) |
| `mathlib.poet` | `pub` functions for the `--abi` C header |
| `poem.poem` | the poem front-end source |
| `mapfilter.poet` | map/filter style with plain functions |
| `globals.poet` | global state and its rules |

The `demo/` directory holds the browser build
(see [WebAssembly](wasm.md)); `bench/` holds the parallel benchmarks
and stress programs.
