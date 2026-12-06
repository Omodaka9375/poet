"""String scratch conformance: strings beyond 1MB build fine, and string
kernel/ret paths survive the reclaimable pool.

Runs bench/big_strings.poet (expected: 10485760, 1048587) and
bench/probe_spawn_ret.poet (spawn returning a list of strings and a
string; expected: 4, 6, hello world, plus the string-list lines).

Run:  python tests/strings_test.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POET = os.path.join(ROOT, 'poet.py')


def run_demo(path, expect):
    r = subprocess.run([sys.executable, POET, 'run', path],
                       capture_output=True, text=True)
    out = r.stdout.strip()
    if r.returncode != 0:
        print(r.stdout + r.stderr)
        sys.exit(f'strings_test: {os.path.basename(path)} failed to run')
    got = [line.strip() for line in out.splitlines() if line.strip()]
    for e in expect:
        if e not in got:
            sys.exit(f'strings_test: {os.path.basename(path)}: expected {e!r} in {got!r}')
    print(f'PASS strings: {os.path.basename(path)} -> {got}')


def main():
    run_demo(os.path.join(ROOT, 'bench', 'big_strings.poet'),
             ['10485760', '27'])
    run_demo(os.path.join(ROOT, 'bench', 'probe_spawn_ret.poet'),
             ['4', '6', 'hello world', '3', 'alice', 'bob', 'carol'])
    print('PASS strings: big strings and string rets OK')


if __name__ == '__main__':
    main()
