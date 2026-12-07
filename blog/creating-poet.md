# Creating Poet: a language that compiles parallel code to plain C

*The story of building a programming language in a month of evenings, and the bugs that taught me how computers actually work.*

---

## Why write a language at all

Every systems programmer eventually hits the same wall: the code that runs fastest is the code that is hardest to read, and the code that reads best is the code that runs slowest. C gives you total control and total responsibility. Python gives you clarity and an interpreter. Nothing in between says "I want this to *read* like a spec and *run* like C."

Poet is my attempt at that middle ground. It is a small systems language with one central idea: **parallel code should be a first-class expression, not a library you wrangle.** A `pmap` over a list compiles to a worker pool with sliced work and arena-managed memory - and the C it compiles to is plain, readable C you can ship anywhere.

```text
pure half: x >
  x / 2;
>;

halved: pmap(half, temps);
```

That's the whole story. No thread pool setup, no allocation strategy, no data races to review. The compiler emits the slicing, the pool, the locks, and the cleanup. On the benchmark workload the parallel version runs 6-7x faster than the sequential loop on an 8-core machine.

The whole compiler is a single Python file - about 7,500 lines - that emits a single C file. No runtime dependency, no virtual machine. `poet.py run app.poet` and you have a native binary.

## The design bet

Three decisions carried the whole project:

**1. Everything compiles to C.** Not LLVM, not WASM-first, not a bytecode VM - plain C. This forced every feature through the same gate: "what C does this become?" If I couldn't answer that, the feature didn't exist. The side effect is enormous leverage: the C ABI is the whole ecosystem. Poet functions can be `pub` and exported in a generated header; C functions can be `extern` and called from Poet. The language embeds in anything that has a C compiler - which is everything.

**2. Parallelism is built-in, not bolted on.** `spawn` creates a task and returns a handle; `join` waits for it; `pmap`, `pfilter` and `preduce` run kernels across a persistent worker pool. Because the compiler owns the whole story - the pool exists once per process, work is sliced into batches, string results are deep-copied into caller-lifetime memory - the parallel code is *shorter* than the sequential version, not longer. That's the actual test for whether parallelism belongs in a language: if the parallel spelling has more lines than the serial one, people will keep writing serial code.

**3. Types are inferred, but the C is always concrete.** A kernel's parameter types come from the list you map it over; a variable's type comes from what you assign it. You write almost no annotations. But there is no "dynamic" anything underneath - by the time C is emitted, every value has a fixed machine type, including 128-bit integers.

## What "done" looked like

Before going public I set a bar that felt almost excessive: no feature ships without a failing-test-first story, and the whole suite runs with one command. It ended up as:

- **69 golden examples** - each with byte-exact expected output
- **98 diagnostic conformance cases** - every error code in the table is *proven reachable* by a program that triggers it
- **310 fuzz programs** - the compiler must never crash, hang, or emit C that doesn't compile
- **A WASM smoke test** - the generated C compiles with emscripten and produces byte-identical output to the native build
- **CI on Windows (clang) and Ubuntu (gcc)** - two compilers, because a language that only works under one compiler is a toy

That discipline sounds like overhead for a solo project. It is the project. Here's why.

## The bug that wasn't there

The most instructive failure of the whole project looked like a race. A `pmap` over three strings would occasionally return the wrong element - about 2 out of 150 runs. Classic flake: unrepeatable, timing-dependent, impossible to pin down.

The root cause was real: parallel string kernels copy their results into a shared bump allocator, and nothing serialized the arena's write pointer. Two workers grabbed the same offset, all result pointers aliased one buffer, and the last write won. The fix was a statically-initialized `SRWLOCK` around the global arena - four lines.

But the *lesson* came after the fix, when the same golden test failed again - deterministically this time, 100 out of 100 runs. A race is intermittent; this was a code generator lying. The kernel body had `len(a)`, the parameter's type was still unresolved when the body was checked, and the compiler had emitted the C array-sizeof idiom (`sizeof(a) / sizeof(a[0])`) - which on a pointer evaluates to 1. Deterministic, wrong, and only visible because the golden suite compares *exact* output. A fuzzy test would have shrugged and moved on.

The distinction matters: **an intermittent failure and a deterministic failure can share one symptom, and treating the second like the first wastes your whole day.**

## The libc trap

The second bug is my favorite, because it's the kind that only exists in the space between platforms.

After adding mixed-type kernels - mapping an Int list to Float results, a struct list to a scalar field - the Windows build started failing to link with `undefined reference to __floattidf`. That's a libgcc helper: the function compilers emit when you convert a 128-bit integer to a double. MSVC and UCRT don't ship it, and neither does clang when targeting Windows.

Fine, I thought - I'll just define it myself in the runtime. A `static` helper, right at the top of the file, before anything uses it. It *still* failed to link. That's when it clicked: clang lowers the implicit conversion to a direct libcall *by symbol name*, bypassing name lookup entirely. A `static` definition has internal linkage, so the linker never sees it. The fix needs external linkage - and here's the fun part: on gcc/Linux, libgcc members are only pulled from the archive when the symbol is still undefined, so a local definition never conflicts. The same four functions, defined once with external linkage, work everywhere.

This bug was invisible on the machine I developed on, invisible in the WASM build, and would have made the language look broken the first time a Windows user touched it. Cross-platform CI caught it in one run.

## What the WASM smoke test caught

The promise "compiles to plain C" pays its biggest dividend when the C doesn't need an OS at all. The emscripten build compiles the *same* generated C with `POET_NO_THREADS` and produces byte-identical output to native. Modern LLVM handles 128-bit integers natively on wasm32, so no fallback was needed.

But the smoke test also caught two code generator bugs that had passed type checking: kernel calls with inline list literals referenced an undeclared temp, and directly indexing a kernel result (`pmap(...)[0]`) subscripted a by-value struct. Both are the same failure class - the compiler emitted invalid C for valid input - and both are the kind of thing that destroys a language's credibility faster than a missing feature. A missing feature has an error message. Broken C has a linker dump.

## What I'd tell anyone building a language

1. **Compile to something boring.** C gave me an ABI, debuggers, sanitizers, and a platform story for free. The interesting work should be in *your* layer, not in reinventing an object file format.

2. **Make the test suite answer "would a user hit this?"** Golden output tests, a diagnostic conformance suite, and a fuzzer that never accepts an internal error cover more real-world ground than any amount of clever unit testing.

3. **Every failure mode is information.** The flaky race taught me about memory ownership across threads. The linker failure taught me how compilers lower conversions. The `sizeof` bug taught me that "the type checker passed" means nothing if codegen makes its own decision. Write the failing case down - it's the most valuable artifact the project will produce.

4. **One file is a feature.** The whole compiler is a single Python file you can read in an afternoon. Constraints breed understanding.

## Where it is now

Poet is on GitHub under MIT: [github.com/Omodaka9375/poet](https://github.com/Omodaka9375/poet), tagged v0.1.0, with CI green on Windows and Ubuntu. The README runs the whole story in six commands, the `bench/` directory has the parallel benchmarks, and `examples/` has the golden tests if you want to see what the language actually looks like.

Next up: publishing the package, growing the standard library, and seeing what happens when someone else's hands are on it - because that's the real test a solo project can't give itself.
