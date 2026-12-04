"""Formatter conformance test (run by make test via run_tests.py import, or
standalone: python tests/fmt_test.py).

For every golden example:
  1. formatting must succeed (token stream preserved);
  2. formatting must be idempotent (format(format(x)) == format(x));
  3. the formatted program must compile and produce identical stdout to the
     original, so whitespace-only formatting provably changes nothing.
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
from poetfmt import format_source  # noqa: E402

EXAMPLES = os.path.join(ROOT, 'examples')
WORK = os.path.join(ROOT, 'build', 'fmt')


def run(exe):
    r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    return r.stdout + r.stderr


def compile_run(path, exe):
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'), 'compile',
                        path, '-o', exe, '--classpath', os.path.join(ROOT, 'lib')],
                       capture_output=True, text=True, timeout=90)
    return r.returncode


def main():
    os.makedirs(WORK, exist_ok=True)
    fails = 0
    for name in sorted(os.listdir(EXAMPLES)):
        if not name.endswith('.poet'):
            continue
        path = os.path.join(EXAMPLES, name)
        src = open(path, encoding='utf-8').read()
        try:
            one = format_source(src, name)
        except Exception as e:
            print(f'FAIL {name}: format: {e}')
            fails += 1
            continue
        # idempotent
        try:
            two = format_source(one, name)
        except Exception as e:
            print(f'FAIL {name}: reformat: {e}')
            fails += 1
            continue
        if one != two:
            print(f'FAIL {name}: not idempotent')
            fails += 1
            continue
        # semantic equality: compile+run original vs formatted
        orig_exe = os.path.join(WORK, name.replace('.poet', '_o.exe'))
        fmt_path = os.path.join(WORK, name)
        fmt_exe = os.path.join(WORK, name.replace('.poet', '_f.exe'))
        with open(fmt_path, 'w', encoding='utf-8') as fh:
            fh.write(one)
        if compile_run(path, orig_exe) != 0:
            print(f'FAIL {name}: original does not compile (baseline)')
            fails += 1
            continue
        if compile_run(fmt_path, fmt_exe) != 0:
            print(f'FAIL {name}: formatted does not compile')
            fails += 1
            continue
        a, b = run(orig_exe), run(fmt_exe)
        if a != b:
            print(f'FAIL {name}: output changed\n  orig={a!r}\n  fmt ={b!r}')
            fails += 1
            continue
        print(f'PASS {name}')
    print(f'\n{fails} formatter failures')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
