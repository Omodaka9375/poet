"""Embedding conformance: poet_run() + poet_reset() with flat memory.

Builds bench/embed_demo.poet to C, compiles bench/embed_host.c against it
(single translation unit), runs the host, and asserts:
  * the no-reset phase shows the arena growing (blocks > 10)
  * the reset phase stays flat (max blocks <= 1)

Run:  python tests/embed_test.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, 'bench')
DEMO = os.path.join(BENCH, 'embed_demo.poet')
HOST_C = os.path.join(BENCH, 'embed_host.c')
DEMO_C = os.path.join(BENCH, 'embed_demo.c')
HOST_EXE = os.path.join(BENCH, '_embed_host.exe')


def main():
    r = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'poet.py'), DEMO, '-o', os.path.join(BENCH, '_embed_demo.exe')],
        capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout + r.stderr)
        sys.exit('embed_test: could not build embed_demo')
    if not os.path.isfile(DEMO_C):
        sys.exit('embed_test: embed_demo.c was not generated')

    cc = os.environ.get('CC', 'clang')
    r = subprocess.run([cc, os.path.basename(HOST_C), '-O2', '-DPOET_NO_MAIN', '-o', '_embed_host.exe'],
                       cwd=BENCH, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout + r.stderr)
        sys.exit('embed_test: host compile failed')

    r = subprocess.run([HOST_EXE], cwd=BENCH, capture_output=True, text=True)
    out = r.stderr
    if r.returncode != 0:
        print(out + r.stdout)
        sys.exit('embed_test: host run failed')
    if 'EMBED_OK' not in out:
        sys.exit('embed_test: EMBED_OK missing')
    for line in out.splitlines():
        if line.startswith('no_reset_blocks='):
            if int(line.split('=')[1]) <= 10:
                sys.exit('embed_test: no-reset phase did not grow; demo is not allocation-heavy')
        if line.startswith('no_reset_scratch='):
            if int(line.split('=')[1]) <= 1:
                sys.exit('embed_test: no-reset scratch did not grow; string churn missing')
        if line.startswith('reset_max_blocks='):
            if int(line.split('=')[1]) > 1:
                sys.exit('embed_test: reset phase did not stay flat')
        if line.startswith('reset_max_scratch='):
            if int(line.split('=')[1]) > 1:
                sys.exit('embed_test: reset scratch did not stay flat')
    print('PASS embed: reset keeps memory flat')


if __name__ == '__main__':
    main()
