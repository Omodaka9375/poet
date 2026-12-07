# Parallel kernels

Poet's reason to exist. Three builtins run *pure* functions over lists
on a persistent worker pool, plus `spawn`/`join` for ad-hoc tasks. All
slicing, allocation, and copying is compiler-managed - the parallel
spelling is never longer than the serial one.

[Home](index.md) | [Tour](tour.md) | [Embedding](embedding.md)

## pmap - map a kernel over a list

```text
pure half: x >
  x / 2;
>;

temps: (2.0, 4.0, 6.0, 8.0);
halved: pmap(half, temps);
log(halved[0]);        // 1
log(halved[3]);        // 4
```

`pmap(f, list)` slices the list into batches, runs each slice on a
pool worker, and reassembles the results. Small lists run inline (no
thread round-trip); the pool is created once per process.

## pfilter - keep the survivors

```text
pure isprime: n >
  is: true;
  if (n < 2) >
    is: false;
  > else >
    d: 2;
    while (d * d <= n) >
      if (n % d == 0) >
        is: false;
      >;
      d :: d + 1;
    >;
  >;
  is;
>;

primes: pfilter(isprime, nums);
log(len(primes));      // 25   (primes up to 100)
```

Full source: [examples/sieve.poet](https://github.com/Omodaka9375/poet/blob/master/examples/sieve.poet).

## preduce - fold a list to a value

```text
pure sum_: a, b >
  a + b;
>;

hot: preduce(sum_, temps);   // 20
```

Same-type folds run in parallel two phases: workers fold private
slices, then the caller combines the partials. An empty list is a
runtime error, not a zero.

## Mixed element and result types

Kernels may take one element type and return another. Every
combination works: scalar to scalar, scalar to struct, struct to
scalar, and strings in either direction. String results are deep-copied
into caller-lifetime memory by the compiler.

```text
point: struct { x, y };

pure mk: x >
  q: point { x, x * 3 };
  q;
>;

m: pmap(mk, (2, 3));       // Int list -> struct list
log(m[1].y);               // 9

pure getx: p >
  p.x;
>;

xs: pmap(getx, (point { 5, 6 }, point { 7, 8 }));   // struct -> Int
log(xs[1]);                // 7

pure label: n >
  "item " + str(n);
>;

ls: pmap(label, (7, 8, 9));   // Int list -> string list
log(ls[0]);                   // item 7
```

Mixed preduce folds with a zero seed (0, 0.0, `""`, or a zero struct)
on the calling thread - a mixed reducer has no combiner for the
parallel two-phase, so that would be incorrect rather than just slow:

```text
student: struct { name, score };
roster: (student { "ana", 91 }, student { "bo", 78 });

pure scoreOf: s >
  s.score;
>;

scores: pmap(scoreOf, roster);

pure add: a, b >
  a + b;
>;

total: preduce(add, scores);   // 169
```

Full source: [examples/gradeavg.poet](https://github.com/Omodaka9375/poet/blob/master/examples/gradeavg.poet).

When a reducer's accumulator is a struct, annotate the parameter (its
type cannot be inferred from its own field reads):

```text
box: struct { lo, hi };

pure bounds: a: box, x >
  b: box { min(a.lo, x), max(a.hi, x) };
  b;
>;

bx: preduce(bounds, nums);
log(bx.lo);            // -3
log(bx.hi);            // 12
```

## Rules that keep it safe

- **Kernels must be `pure`.** A kernel that reads globals or has side
  effects is rejected at compile time - the data races cannot happen.
- **Strings crossing kernels are copied.** A worker's scratch is
  reclaimed after every task; results are moved to caller memory.
- **Structs with string fields are fixed up** in the worker, so
  `struct -> struct` kernels with string fields are safe.
- **Results are real lists.** Index them, take their length, feed them
  into the next kernel - including inline: `pmap(label, (12, 13))[1]`.

## spawn and join - ad-hoc tasks

```text
w: spawn worker(1, "x");
r: join(w);
```

`spawn` returns a handle immediately; `join` waits and yields the
result. Handles are typed, so a list of handles joins element-wise.
Task arenas are reclaimed at task end - a task cannot leak.

## What it costs

The benchmark suite (`tools/bench_par.py`) compares the parallel
kernel against the same work in a sequential loop on an 8-core
machine: **6-7x speedup** on the heavy kernel, identical output. The
wasm build runs the same code single-threaded (browsers get no worker
pool by default) - see [WebAssembly](wasm.md).
