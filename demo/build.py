#!/usr/bin/env python
"""Build the browser demo: compile examples/threads3.poet to C, then to a
single self-contained JS file (wasm inlined, file://-openable).

Run: python demo/build.py
Requires emsdk at build/emsdk (see tests/wasm_test.py) and node optional.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, 'demo')
SRC = os.path.join(ROOT, 'examples', 'threads3.poet')
EMSDK = os.path.join(ROOT, 'build', 'emsdk')
EMCC = os.path.join(EMSDK, 'upstream', 'emscripten', 'emcc.exe')
C_OUT = os.path.join(ROOT, 'examples', 'threads3.c')  # compile emits next to source
JS_OUT = os.path.join(DEMO, 'poet_demo.js')

env = dict(os.environ, EMSDK=EMSDK)


def main():
    if not os.path.exists(EMCC):
        print('emcc not found at build/emsdk - run the emsdk install first')
        sys.exit(1)

    # 1. Poet -> C (no threads: wasm has no worker pool by default)
    p = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'),
                        'compile', SRC, '--no-threads'],
                       capture_output=True, text=True, cwd=ROOT)
    if p.returncode != 0:
        print(p.stdout + p.stderr)
        sys.exit(1)
    print('compiled to C:', C_OUT)

    # 2. C -> single-file JS (wasm inlined, no fetch, works from file://)
    p = subprocess.run([EMCC, C_OUT, '-DPOET_NO_THREADS',
                        '-o', JS_OUT,
                        '-sSINGLE_FILE=1',
                        '-sMODULARIZE=1',
                        '-sEXPORT_NAME=createPoetDemo',
                        '-sEXIT_RUNTIME=1',
                        '-sALLOW_MEMORY_GROWTH=1'],
                       capture_output=True, text=True, env=env, cwd=ROOT)
    if p.returncode != 0:
        print(p.stderr)
        sys.exit(1)
    print('built:', JS_OUT, f'({os.path.getsize(JS_OUT)} bytes)')


if __name__ == '__main__':
    main()
