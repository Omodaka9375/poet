"""Tests for the three unlocks: math builtins, POET_NO_THREADS, --abi.

Run: python tests/unlock_test.py
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
POET = os.path.join(ROOT, 'poet.py')
CC = os.environ.get('CC', 'clang')
TMP = tempfile.mkdtemp(prefix='poet_unlock_')


def run_compiler(args):
    return subprocess.run([sys.executable, POET] + args,
                          capture_output=True, text=True, cwd=ROOT)


def check(name, cond, detail=''):
    if cond:
        print(f'  ok   {name}')
        return True
    print(f'  FAIL {name} {detail}')
    UNLOCK_FAILURES.append(name)
    return False


UNLOCK_FAILURES = []

# ---- 1. math builtins ------------------------------------------------------
print('[1] math builtins')
demo = os.path.join(TMP, 'math.poet')
with open(demo, 'w') as f:
    f.write('''
pure root: x >
  sqrt(x);
>;
vals: (4.0, 9.0, 16.0);
r: pmap(root, vals);
log(r[0]);
log(r[2]);
log(pow(2.0, 10.0));
log(abs(-42));
log(abs(-2.5));
log(min(3, 7));
log(max(3.5, 2.0));
log(floor(2.7));
log(ceil(2.1));
log(round(2.5));
log(ln(exp(2.0)));
''')
p = run_compiler(['run', demo])
out = [l.strip() for l in p.stdout.strip().splitlines()]
check('math run exits 0', p.returncode == 0, p.stderr[:300])
check('math values correct',
      out == ['2', '4', '1024', '42', '2.5', '3', '3.5', '2', '3', '3', '2'],
      str(out))

# math builtins are pure: usable in pure functions and parallel kernels
bad = os.path.join(TMP, 'math_bad.poet')
with open(bad, 'w') as f:
    f.write('''
pure t: x >
  sqrt(x);
>;
log(t(-1.0));
''')
p = run_compiler(['check', bad])
check('sqrt on numeric arg passes check', p.returncode == 0, p.stderr[:300])
with open(bad, 'w') as f:
    f.write('log(sqrt("x"));\n')
p = run_compiler(['check', bad])
check('sqrt on String rejected (P1018)', 'P1018' in p.stderr, p.stderr[:200])

# ---- 2. POET_NO_THREADS ----------------------------------------------------
print('[2] POET_NO_THREADS')
demo = os.path.join(ROOT, 'bench', 'nothreads_demo.poet')
nt_exe = os.path.join(TMP, 'nt.exe')
p = run_compiler(['compile', demo, '--no-threads', '-o', nt_exe])
check('no-threads build exits 0', p.returncode == 0, p.stderr[:400])
r1 = subprocess.run([nt_exe], capture_output=True, text=True, timeout=60)
p2 = run_compiler(['compile', demo, '-o', os.path.join(TMP, 'thr.exe')])
r2 = subprocess.run([os.path.join(TMP, 'thr.exe')], capture_output=True, text=True,
                    timeout=60)
check('no-threads output matches threaded', r1.stdout == r2.stdout and r1.returncode == 0,
      f'{r1.stdout!r} vs {r2.stdout!r}')

# embed + spawn-arena suites also pass under NO_THREADS
p = subprocess.run([sys.executable, os.path.join(ROOT, 'tests', 'embed_test.py')],
                   capture_output=True, text=True, cwd=ROOT,
                   env={**os.environ, 'POET_CFLAGS': '-DPOET_NO_THREADS'})
check('embed suite passes with -DPOET_NO_THREADS', p.returncode == 0, p.stdout[-300:])

# ---- 3. --abi --------------------------------------------------------------
print('[3] --abi C header')
src = os.path.join(ROOT, 'bench', 'abi_demo.poet')
base = os.path.join(TMP, 'abi_mod')
shutil_src = open(src).read()
mod = base + '.poet'
with open(mod, 'w') as f:
    f.write(shutil_src)
p = run_compiler(['compile', mod, '--abi'])
check('abi build exits 0', p.returncode == 0, p.stderr[:400])
header = base + '.h'
h = open(header).read() if os.path.exists(header) else ''
check('header written', os.path.exists(header))
check('header has square', '__int128 square(__int128);' in h)
check('header has scale', 'double scale(double, double);' in h)
check('header has shout', 'const char* shout(const char*);' in h)
check('header has guard', '#ifndef POET_ABI_ABI_MOD' in h)

host = os.path.join(TMP, 'host.c')
with open(host, 'w') as f:
    f.write('''
#include <stdio.h>
#include <string.h>
#include "abi_mod.h"
double poet_ext_host_scale(double x, double k) { return x * k; }
int main(void) {
    if (square(21) != 441) { puts("FAIL square"); return 1; }
    if (scale(3.5, 2.0) != 7.0) { puts("FAIL scale"); return 1; }
    if (maxabs(-9, 4) != 9) { puts("FAIL maxabs"); return 1; }
    if (strcmp(shout("ok"), "ok") != 0) { puts("FAIL shout"); return 1; }
    puts("ABI_OK");
    return 0;
}
''')
host_exe = os.path.join(TMP, 'host.exe')
host_cmd = [CC, host, base + '.o', '-o', host_exe]
if os.name != 'nt':
    # gcc does not link libm by default; the abi module calls the
    # math builtins
    host_cmd += ['-lm', '-pthread']
p = subprocess.run(host_cmd,
                   capture_output=True, text=True, cwd=TMP)
check('host links', p.returncode == 0, p.stderr[:400])
if p.returncode == 0:
    r = subprocess.run([host_exe], capture_output=True, text=True, timeout=60)
    check('host runs: all ABI calls correct',
          r.returncode == 0 and 'ABI_OK' in r.stdout, r.stdout + r.stderr[:200])

# ABI rejects un-annotated pub functions with P1300
bad = os.path.join(TMP, 'abi_bad.poet')
with open(bad, 'w') as f:
    f.write('pub f: x >\n  x;\n>;\n')
p = run_compiler(['compile', bad, '--abi'])
check('untyped ABI param rejected (P1300)', 'P1300' in p.stderr, p.stderr[:300])

# extern declaration: unknown type rejected, purity enforced
bad = os.path.join(TMP, 'ext_bad.poet')
with open(bad, 'w') as f:
    f.write('extern g: Foo(Int);\n')
p = run_compiler(['check', bad])
check('extern with List rejected (P0419)', 'P0419' in p.stderr, p.stderr[:300])
bad = os.path.join(TMP, 'ext_pure.poet')
with open(bad, 'w') as f:
    f.write('''
extern h: Float(Float);
pure f: x >
  h(x);
>;
''')
p = run_compiler(['check', bad])
check('pure fn cannot call extern', 'not pure' in p.stderr or 'P0900' in p.stderr,
      p.stderr[:300])

print()
if UNLOCK_FAILURES:
    print(f'FAILURES: {UNLOCK_FAILURES}')
    sys.exit(1)
print('ALL UNLOCK TESTS PASS')
