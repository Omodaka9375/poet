"""WASM smoke test: Poet output compiles with emcc and runs in node,
byte-identical to the native build. Covers the standalone runtime and the
C ABI (--abi header + host-provided extern). Skipped when emsdk or node
are not installed.

Run: python tests/wasm_test.py
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POET = os.path.join(ROOT, 'poet.py')
EMSDK = os.path.join(ROOT, 'build', 'emsdk')
EMCC = os.path.join(EMSDK, 'upstream', 'emscripten', 'emcc.exe')
TMP = tempfile.mkdtemp(prefix='poet_wasm_')
FAILS = []


def check(name, cond, detail=''):
    if cond:
        print(f'  ok   {name}')
        return
    print(f'  FAIL {name} {detail}')
    FAILS.append(name)


if not os.path.exists(EMCC):
    print('SKIP: emsdk not installed (build/emsdk missing)')
    sys.exit(0)

env = {**os.environ, 'EMSDK': EMSDK}


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT,
                          timeout=600, **kw)


# ---- 1. standalone program: native vs wasm must be identical ---------------
print('[1] standalone runtime in wasm')
demo = os.path.join(ROOT, 'bench', 'wasm_demo.poet')
p = run([sys.executable, POET, 'compile', demo, '--no-threads', '--keep-c',
         '-o', os.path.join(TMP, 'native.exe')])
check('native build exits 0', p.returncode == 0, p.stderr[:300])
r_native = subprocess.run([os.path.join(TMP, 'native.exe')],
                          capture_output=True, text=True, timeout=120)

c_file = os.path.join(TMP, 'wasm_demo.c')
src = open(os.path.join(ROOT, 'bench', 'wasm_demo.c'), encoding='utf-8').read()
with open(c_file, 'w', encoding='utf-8') as f:
    f.write(src)
js = os.path.join(TMP, 'wasm_demo.js')
p = run([EMCC, c_file, '-DPOET_NO_THREADS', '-o', js,
         '-sEXIT_RUNTIME=1', '-sALLOW_MEMORY_GROWTH=1'], env=env)
check('emcc exits 0', p.returncode == 0, p.stderr[:400])
r_wasm = subprocess.run(['node', js], capture_output=True, text=True, timeout=300)
check('wasm output identical to native',
      r_wasm.returncode == 0 and r_wasm.stdout == r_native.stdout,
      f'wasm={r_wasm.stdout!r} native={r_native.stdout!r} {r_wasm.stderr[:200]}')

# ---- 2. the C ABI: pub functions + host-provided extern --------------------
print('[2] C ABI in wasm')
p = run([sys.executable, POET, 'compile',
         os.path.join(ROOT, 'bench', 'abi_demo.poet'), '--abi', '--keep-c'])
check('abi build exits 0', p.returncode == 0, p.stderr[:300])
abi_c = os.path.join(ROOT, 'bench', 'abi_demo.c')
host_c = os.path.join(ROOT, 'bench', 'wasm_abi_host.c')
js2 = os.path.join(TMP, 'wasm_abi.js')
p = run([EMCC, host_c, abi_c, '-DPOET_NO_THREADS', '-DPOET_NO_MAIN',
         '-o', js2, '-sEXIT_RUNTIME=1'], env=env)
check('emcc abi exits 0', p.returncode == 0, p.stderr[:400])
r = subprocess.run(['node', js2], capture_output=True, text=True, timeout=300)
check('wasm ABI calls correct',
      r.returncode == 0 and 'WASM ABI OK' in r.stdout,
      r.stdout + r.stderr[:200])

print()
if FAILS:
    print(f'FAILURES: {FAILS}')
    sys.exit(1)
print('WASM SMOKE TEST PASS')
