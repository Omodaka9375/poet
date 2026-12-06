"""Per-task arena conformance: spawn loops do not grow the global arena.

Builds bench/spawn_demo.poet (2000 spawns, each task builds a 200-element
list), compiles bench/spawn_host.c against the generated C, and asserts:
  * the program's sum is correct (per-task arenas did not corrupt results)
  * the global arena stays <= 2 blocks after the run (without per-task
    arenas this run would grow by ~a dozen blocks)

Run:  python tests/spawn_arena_test.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, 'bench')
DEMO = os.path.join(BENCH, 'spawn_demo.poet')
HOST_C = os.path.join(BENCH, 'spawn_host.c')
DEMO_C = os.path.join(BENCH, 'spawn_demo.c')
HOST_EXE = os.path.join(BENCH, '_spawn_host.exe')


def main():
    r = subprocess.run(
        [sys.executable, os.path.join(ROOT, 'poet.py'), DEMO, '-o', os.path.join(BENCH, '_spawn_demo.exe')],
        capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout + r.stderr)
        sys.exit('spawn_arena_test: could not build spawn_demo')
    if not os.path.isfile(DEMO_C):
        sys.exit('spawn_arena_test: spawn_demo.c was not generated')

    # correctness: the program's own result
    r = subprocess.run([os.path.join(BENCH, '_spawn_demo.exe')],
                       capture_output=True, text=True)
    if r.returncode != 0 or r.stdout.strip() != '439600000':
        sys.exit(f'spawn_arena_test: wrong sum: {r.stdout.strip()!r} (rc={r.returncode})')

    cc = os.environ.get('CC', 'clang')
    r = subprocess.run([cc, os.path.basename(HOST_C), '-O2', '-DPOET_NO_MAIN', '-o', '_spawn_host.exe'],
                       cwd=BENCH, capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stdout + r.stderr)
        sys.exit('spawn_arena_test: host compile failed')

    r = subprocess.run([HOST_EXE], cwd=BENCH, capture_output=True, text=True)
    out = r.stderr
    if r.returncode != 0:
        print(out + r.stdout)
        sys.exit('spawn_arena_test: host run failed')
    if 'SPAWN_OK' not in out:
        sys.exit('spawn_arena_test: arena grew across the spawn loop')
    print('PASS spawn arena: task-internal allocations reclaimed at task end')


if __name__ == '__main__':
    main()
