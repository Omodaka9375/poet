# WebAssembly

Poet's generated C compiles with emscripten, and the result is
byte-identical to the native build. 128-bit integers are native
(`i128`) on wasm32 - no fallback.

[Home](index.md) | [Tour](tour.md) | [Parallel](parallel.md) | [Embedding](embedding.md)

## The pipeline

```text
python poet.py compile app.poet --no-threads --keep-c -o app.exe
emcc app.c -DPOET_NO_THREADS -o app.js -sEXIT_RUNTIME=1 -sALLOW_MEMORY_GROWTH=1
node app.js
```

**Try it now:** the [playground](play.html) runs four prebuilt programs
in this page.

`--no-threads` is required: browsers give wasm no threads, so kernels
run sequentially. The generated C contains zero thread API under that
flag, so it links clean.

## The ready-made browser demo

[`demo/`](https://github.com/Omodaka9375/poet/tree/master/demo) in the
repo builds the parallel-kernel example into a **single self-contained
JS file** - the wasm is inlined as base64, so there is no fetch and no
server needed:

```text
python demo/build.py        # needs emsdk at build/emsdk
```

then open `demo/index.html` straight from disk. The page shows the
kernel source and prints the output - the same `1 4 20 a ccc ccc` the
native build produces.

```html
<script src="poet_demo.js"></script>
<script>
  createPoetDemo({
    print: t => { out.textContent += t + '\n'; },
  });   // main() runs at instantiation; the promise resolves after exit
</script>
```

Two things worth knowing:

- `-sSINGLE_FILE=1` inlines the wasm; without it, browsers block
  `fetch()` of a `.wasm` from `file://` URLs.
- emcc's modularized build auto-runs `main` during instantiation - do
  not also call `callMain()`, or you get
  `main called after runtime exit`.

## The ABI works in wasm too

`--abi` output compiles with `-DPOET_NO_MAIN`, and a wasm host can call
`pub` functions while supplying `extern` symbols itself - the same
header that a native host uses. `tests/wasm_test.py` asserts both the
native-vs-wasm output identity and the ABI calls in wasm (it skips
cleanly when `build/emsdk` is not installed).

## What does not work in the browser

The worker pool: kernels fall back to sequential execution. Parallel
speedup is native-only.
