"""Poet vs handwritten-C benchmark.

Acceptance (from DESIGN.md): the Poet binary and the handwritten-C binary
must print byte-identical stdout, and Poet's runtime must be within 2x of C.
Both are compiled with identical clang flags; only the compiler front-end
(poet.py -> C, or C directly) differs. The C baseline mirrors what poet.py
emits so the outputs cannot diverge.

Run:  python tools/bench.py            (make bench)
"""
import os
import statistics
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BENCH = os.path.join(ROOT, 'bench')
WORK = os.path.join(ROOT, 'build', 'bench')
CC = os.environ.get('CC', 'clang')
FLAGS = os.environ.get('POET_BENCH_FLAGS', '-O1').split()
RUNS = int(os.environ.get('POET_BENCH_RUNS', '5'))


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout


def timed(exe):
    out, times = None, []
    for _ in range(RUNS):
        import time
        t0 = time.perf_counter()
        rc, out = run([exe])
        times.append(time.perf_counter() - t0)
        if rc != 0:
            raise RuntimeError(f'{exe} exited {rc}')
    return out, min(times)


def main():
    os.makedirs(WORK, exist_ok=True)
    poet_src = os.path.join(BENCH, 'poet_sum_sq.poet')
    c_src = os.path.join(BENCH, 'poet_sum_sq.c')
    poet_exe = os.path.join(WORK, 'poet_sum_sq_poet.exe')
    c_exe = os.path.join(WORK, 'poet_sum_sq_c.exe')

    # compile poet (flags injected via POET_CFLAGS so both sides match),
    # then the handwritten C baseline with the same flags.
    env = dict(os.environ)
    env['POET_CFLAGS'] = ' '.join(FLAGS)
    rc = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'),
                         'compile', poet_src, '-o', poet_exe],
                        env=env, capture_output=True, text=True).returncode
    if rc != 0:
        print('poet compile failed', file=sys.stderr)
        sys.exit(1)
    rc = subprocess.run([CC, c_src, '-o', c_exe] + FLAGS,
                        capture_output=True, text=True).returncode
    if rc != 0:
        print('C baseline compile failed', file=sys.stderr)
        sys.exit(1)

    po, pt = timed(poet_exe)
    co, ct = timed(c_exe)
    ratio = pt / ct if ct else 0
    ok = (po == co) and ratio <= 2.0
    print(f'identical_output={po == co}  (poet {po.strip()!r} vs c {co.strip()!r})')
    print(f'c={ct * 1e3:.1f}ms  poet={pt * 1e3:.1f}ms  ratio={ratio:.2f}x  '
          f'flags={" ".join(FLAGS)}')
    print(f'PASS' if ok else 'FAIL')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
