"""Poet parallel-kernel benchmark: pmap/preduce vs sequential loops.

Runs pairs of programs that compute the same result: a sequential Poet
loop and a Poet pmap+preduce pipeline. The first pair is a trivial kernel
(x * x) over 1M ints - it shows the thread-spawn overhead floor. The
second pair is a 1000-iteration kernel over 200k ints - it shows what
real parallel speedup looks like once the kernel is heavy enough.

Run:  python tools/bench_par.py
"""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, 'build', 'bench')
CC = os.environ.get('CC', 'clang')
FLAGS = os.environ.get('POET_BENCH_FLAGS', '-O1').split()
RUNS = int(os.environ.get('POET_BENCH_RUNS', '5'))

PAIRS = [
    ('par_seq', 'par_pmap',
     'trivial kernel (x*x), 1M Int'),
    ('par_heavy_seq', 'par_heavy_pmap',
     'heavy kernel (1k mul-add iters), 1M Int'),
]


def build(name):
    src = os.path.join(ROOT, 'bench', name + '.poet')
    exe = os.path.join(WORK, name + '_poet.exe')
    env = dict(os.environ)
    env['POET_CFLAGS'] = ' '.join(FLAGS)
    rc = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'),
                         'compile', src, '-o', exe],
                        env=env, capture_output=True, text=True).returncode
    if rc != 0:
        print(f'{name}: compile failed', file=sys.stderr)
        sys.exit(1)
    return exe


def timed(exe):
    out, times = None, []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        r = subprocess.run([exe], capture_output=True, text=True, timeout=300)
        times.append(time.perf_counter() - t0)
        if r.returncode != 0:
            raise RuntimeError(f'{exe} exited {r.returncode}')
        out = r.stdout
    return out, min(times)


def main():
    os.makedirs(WORK, exist_ok=True)
    built = {}
    for seq_name, par_name, label in PAIRS:
        if seq_name not in built:
            built[seq_name] = build(seq_name)
        if par_name not in built:
            built[par_name] = build(par_name)
        seq_out, seq_t = timed(built[seq_name])
        par_out, par_t = timed(built[par_name])
        same = seq_out.strip() == par_out.strip()
        speedup = seq_t / par_t if par_t else 0
        print(f'{label}:')
        print(f'  sequential  {seq_t*1e3:8.1f}ms  out={seq_out.strip()}')
        print(f'  parallel    {par_t*1e3:8.1f}ms  out={par_out.strip()}')
        print(f'  identical_output={same}  speedup={speedup:.2f}x')
        if not same:
            print('FAIL: outputs differ')
            sys.exit(1)
    print('PASS')


if __name__ == '__main__':
    main()
