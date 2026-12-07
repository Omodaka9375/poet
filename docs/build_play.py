#!/usr/bin/env python
"""Build the docs playground: every docs/play/*.poet becomes a single
self-contained wasm JS module (docs/play/<name>.js) that play.html loads.

Run: python docs/build_play.py
Requires emsdk at build/emsdk (see tests/wasm_test.py).
"""
import glob
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLAY = os.path.join(ROOT, 'docs', 'play')
EMSDK = os.path.join(ROOT, 'build', 'emsdk')
EMCC = os.path.join(EMSDK, 'upstream', 'emscripten', 'emcc.exe')

env = dict(os.environ, EMSDK=EMSDK)


def main():
    if not os.path.exists(EMCC):
        print('emcc not found at build/emsdk - install emsdk first')
        sys.exit(1)

    for src in sorted(glob.glob(os.path.join(PLAY, '*.poet'))):
        name = os.path.splitext(os.path.basename(src))[0]
        c_file = src[:-5] + '.c'
        js_out = os.path.join(PLAY, name + '.js')

        p = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'),
                            'compile', src, '--no-threads'],
                           capture_output=True, text=True, cwd=ROOT)
        if p.returncode != 0:
            print(p.stdout + p.stderr)
            sys.exit(1)

        p = subprocess.run([EMCC, c_file, '-DPOET_NO_THREADS',
                            '-o', js_out,
                            '-sSINGLE_FILE=1',
                            '-sMODULARIZE=1',
                            '-sEXPORT_NAME=play_' + name,
                            '-sEXIT_RUNTIME=1',
                            '-sALLOW_MEMORY_GROWTH=1'],
                           capture_output=True, text=True, env=env, cwd=ROOT)
        if p.returncode != 0:
            print(p.stderr)
            sys.exit(1)
        os.remove(c_file)
        print(f'{name}: {os.path.getsize(js_out)} bytes')


if __name__ == '__main__':
    main()
