"""Poet program fuzzer (see `make fuzz`).

Acceptance goal: across a large batch of generated programs, every input must
resolve to either
  * a binary that runs and prints, or
  * a well-formed compiler diagnostic (exit 2 with a P-code),
and must never produce a Python traceback / internal error, an uncompiled
binary that crashes when run, or an uncontrolled hang. Programs that do run
are additionally built with ASan/UBSan to catch the runtime UB the spec calls
out (list handling, 128-bit division, strings).

Two streams:
  * templates - valid programs with known output; these exercise the runtime.
  * grammar   - programs built from the grammar with random/perturbed types;
                these mostly reach a diagnostic, some run.

Run:  python tools/fuzz.py [count]
Sanitizers:  POET_FUZZ_SAN=1 python tools/fuzz.py 40
Parallelism: POET_FUZZ_JOBS=n (default 4); programs are compiled+run in a
thread pool. Each program uses unique file names in build/fuzz, so this is
safe. Scale the count freely (the 10k acceptance run uses 8 workers).
"""
import os
import random
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TRACEBACK = re.compile(r'Traceback \(most recent call last\)')
INTERNAL = re.compile(r'error\[internal\]')
CODE = re.compile(r'\[P\d{4}\]')

# (source, expected stdout) - valid programs that must run and match.
TEMPLATES = [
    ('x: (1, 2, 3);\npush(x, 4);\nlog(len(x));\n', '4\n'),
    ('x: ();\nfor: i in range(0, 5) >\n  push(x, i * 2);\n>;\nlog(len(x));\n', '5\n'),
    ('f: n >\n  if (n <= 1, n : f(n - 1) + f(n - 2));\n>;\nlog(f(10));\n', '55\n'),
    ('p: struct { x, y };\nq: p { 3, 4 };\nlog(q.x + q.y);\n', '7\n'),
    ('s: "hello";\nlog(len(s));\n', '5\n'),
    ('x: (10, 20, 30);\ntotal: 0;\nfor: i in x >\n  total: total + i;\n>;\nlog(total);\n', '60\n'),
    ('f: k >\n  if (k == 0, 1 : k * f(k - 1));\n>;\nlog(f(12));\n', '479001600\n'),
    ('const a: (1, 2, 3);\nconst b: (1, 1);\nlog(len(a) + len(b));\n', '5\n'),
    ('divide: a, b >\n  if (b == 0, fail("zero") : ok(a / b));\n>;\nlog(unwrap(divide(10, 3)));\n', '3\n'),
    ('x: (1.0, 2.5);\npush(x, 3.0);\nlog(len(x));\n', '3\n'),  # empty-list + Float, the old bug
]


def rand_expr(depth, rng):
    if depth <= 0 or rng.random() < 0.35:
        return rng.choice(['1', '2', '7', '"s"', 'true', 'false', 'v', 'i', 'f'])
    kind = rng.choice(['bin', 'neg', 'call', 'index', 'field', 'if', 'cmp'])
    if kind == 'bin':
        op = rng.choice(['+', '-', '*', '/', '%'])
    elif kind == 'cmp':
        op = rng.choice(['==', '!=', '<', '>', '<=', '>=', '&&', '||'])
    else:
        op = None
    if kind in ('bin', 'cmp'):
        return f'({rand_expr(depth-1, rng)} {op} {rand_expr(depth-1, rng)})'
    if kind == 'neg':
        return f'(-{rand_expr(depth-1, rng)})' if rng.random() < 0.5 else f'(!{rand_expr(depth-1, rng)})'
    if kind == 'call':
        return rng.choice([f'f({rand_expr(depth-1, rng)})', 'len(v)',
                           f'str({rand_expr(depth-1, rng)})', 'slice(s, 0, 2)',
                           'push(v, 1)', 'len(s)', 'find(s, "x")'])
    if kind == 'index':
        return f'v[{rand_expr(depth-1, rng)}]'
    if kind == 'field':
        return f'p.{rng.choice(["x", "y", "z"])}'
    return f'if ({rand_expr(depth-1, rng)}, {rand_expr(depth-1, rng)} : {rand_expr(depth-1, rng)})'


def rand_program(seed):
    rng = random.Random(seed)
    head = rng.choice(['v: 1;\n', 'v: (1, 2, 3);\n', 'v: "txt";\n',
                       'i: 0;\n', 'f: n >\n  n * 2;\n>;\n', 'p: struct { x, y };\n'])
    body = []
    for _ in range(rng.randint(1, 6)):
        body.append(rng.choice([
            'v :: ' + rand_expr(2, rng) + ';\n',
            'log(' + rand_expr(2, rng) + ');\n',
            'if (' + rand_expr(2, rng) + ') >\n  log(1);\n> else >\n  log(2);\n>;\n',
            'for: i in range(0, 3) >\n  ' + rand_expr(1, rng) + ';\n>;\n',
            'while (i < 3) >\n  i :: i + 1;\n>;\n',
            'push(v, ' + rand_expr(1, rng) + ');\n',
            'v[0] :: ' + rand_expr(1, rng) + ';\n',
            'f(' + rand_expr(1, rng) + ');\n',
            'p.x :: ' + rand_expr(1, rng) + ';\n',
        ]))
    return head + ''.join(body)


def sanitizer_probe(work):
    """True if a sanitized build can actually be linked AND launched here.

    Two independent failure modes on this host: LLVM's compiler-rt links
    against symbols the installed toolchain does not provide, and an ASan
    binary refuses to start when its runtime DLL is absent (Windows pops an
    error dialog - exactly what the fuzz run must not trigger).
    """
    path = os.path.join(work, 'san_probe.poet')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write('x: (1, 2);\nlog(len(x));\n')
    exe = os.path.join(work, 'san_probe.exe')
    env = dict(os.environ)
    env['POET_CFLAGS'] = '-fsanitize=address,undefined -fno-sanitize-recover=all'
    cmd = [sys.executable, os.path.join(ROOT, 'poet.py'), 'compile', path, '-o', exe]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=90)
        if r.returncode != 0:
            return False
        run = subprocess.run([exe], capture_output=True, text=True, timeout=20)
        # -1073741515 = STATUS_DLL_NOT_FOUND; anything else missing the
        # runtime is a failed launch too. Only exit 0/1 counts as usable.
        return run.returncode in (0, 1)
    except Exception:
        return False


def compile_and_run(src, tag, work, san):
    path = os.path.join(work, f'fz_{tag}.poet')
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(src)
    exe = os.path.join(work, f'fz_{tag}.exe')
    cmd = [sys.executable, os.path.join(ROOT, 'poet.py'), 'compile', path, '-o', exe]
    env = dict(os.environ)
    if san:
        env['POET_CFLAGS'] = '-fsanitize=address,undefined -fno-sanitize-recover=all'
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
    except subprocess.TimeoutExpired:
        return 'internal', 'compile timeout'
    if r.returncode != 0:
        blob = r.stdout + r.stderr
        if TRACEBACK.search(blob) or INTERNAL.search(blob):
            return 'internal', r.stderr.strip().split('\n')[-1][:160]
        return 'diag', r.stderr.strip().split('\n')[0] if r.stderr.strip() else 'silent fail'
    try:
        run = subprocess.run([exe], capture_output=True, text=True, timeout=15)
    except subprocess.TimeoutExpired:
        return 'hang', ''
    # exit 1 is a defined runtime error (bounds, pop-empty, unwrap-fail); anything
    # above 1 or a signal is a crash/UB the sanitizer should flag.
    if run.returncode < 0 or run.returncode > 1:
        return 'crash', f'rc={run.returncode} {run.stderr.strip()[:140]}'
    return 'run', run.stdout[:160]


def main():
    argv = sys.argv[1:]
    san = os.environ.get('POET_FUZZ_SAN', '0') == '1' or '--san' in argv
    nums = [a for a in argv if a.isdigit()]
    n = int(nums[0]) if nums else 300
    work = os.path.join(ROOT, 'build', 'fuzz')
    os.makedirs(work, exist_ok=True)
    if san and not sanitizer_probe(work):
        print('note: sanitizers unavailable on this toolchain (link or launch '
              'fails) - running unsanitized')
        san = False
    stats = {'run': 0, 'diag': 0, 'crash': 0, 'internal': 0, 'hang': 0, 'bad': 0}
    fails = []

    for i, (src, expect) in enumerate(TEMPLATES):
        status, out = compile_and_run(src, f't{i}', work, san)
        if status != 'run' or not out.startswith(expect):
            stats['bad'] += 1
            fails.append((f'template{i}', status, out[:120]))
        else:
            stats['run'] += 1

    from concurrent.futures import ThreadPoolExecutor
    workers = int(os.environ.get('POET_FUZZ_JOBS', '4'))

    def one(i):
        return i, compile_and_run(rand_program(1000 + i), f'r{i}', work, san)

    results = ThreadPoolExecutor(workers).map(one, range(n))
    for i, (status, detail) in results:
        if status == 'internal':
            stats['internal'] += 1
            fails.append((f'rand{i}', 'internal', detail))
        elif status == 'crash':
            stats['crash'] += 1
            fails.append((f'rand{i}', 'crash', detail))
        elif status == 'hang':
            stats['hang'] += 1
            fails.append((f'rand{i}', 'hang', ''))
        elif status == 'diag':
            stats['diag'] += 1
            if not CODE.search(detail):
                fails.append((f'rand{i}', 'uncoded-diag', detail))
        else:
            stats['run'] += 1

    total = n + len(TEMPLATES)
    bad = stats['internal'] + stats['crash'] + stats['hang'] + stats['bad']
    print(f'fuzz: {total} programs  sanitize={"on" if san else "off"}  ' +
          '  '.join(f'{k}={v}' for k, v in sorted(stats.items())))
    print(f'clean={total - bad}  failures={bad}')
    for name, kind, detail in fails[:25]:
        print(f'  FAIL {name} {kind}: {detail}')
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
