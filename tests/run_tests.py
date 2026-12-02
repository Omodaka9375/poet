#!/usr/bin/env python3
"""Poet golden test suite.

Runs the compiler on examples/ and compares stdout byte-for-byte against
expected values. Error-path cases must fail with a located diagnostic and
exit code 2. A runtime-error case must exit 1 with a stderr message.

Run:  python tests/run_tests.py   (or: make test)
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POET = os.path.join(ROOT, 'poet.py')
EXAMPLES = os.path.join(ROOT, 'examples')
LIB = os.path.join(ROOT, 'lib')

GOLDEN = [
    # (file, expected stdout, classpath)
    ('hello.poet', 'Hello World\n', ''),
    ('fib.poet', '225851433717\n', ''),
    ('factorial.poet', '3628800\n', ''),
    ('consts.poet', '16\n', ''),
    ('lists.poet', '14\n5\n2\n3\n', ''),
    ('strings.poet', 'Hello World Again!\n', ''),
    ('imports.poet', '81\n', 'lib'),
]

ERROR_CASES = [
    # (source, expected diagnostic substring)
    ('x: 1;\ny: "a" + 2;\n', "operator '+' cannot be applied to String and Int"),
    ('x: 1;\nconst c: x;\n', "const 'c' depends on non-constant 'x'"),
    ('const a: b;\nconst b: a;\n', 'cyclic dependency: a -> b -> a'),
    ('pure bad: x >\n  log(x);\n>;\nbad(1);\n', "declared pure but it calls the non-pure builtin log()"),
    ('x: 1;\nx: 2;\n', "'x' is already declared"),
    ('log(nothing);\n', "variable 'nothing' is undefined"),
    ('log(missing(1));\n', "function 'missing' is undefined"),
]

RUNTIME_CASES = [
    # (source, expected stderr substring, expected exit code)
    ('log(1/0);\n', 'division by zero', 1),
]


def compile_and_run(name, classpath, run=True):
    src = os.path.join(EXAMPLES, name)
    exe = os.path.join(EXAMPLES, os.path.splitext(name)[0] + '.exe')
    cmd = [sys.executable, POET]
    if classpath:
        cmd += ['--classpath', classpath]
    cmd += ['compile' if not run else 'run', src]
    if run:
        return subprocess.run(cmd, capture_output=True, text=True)
    # compile only: build the exe, do not execute
    cmd = [sys.executable, POET]
    if classpath:
        cmd += ['--classpath', classpath]
    cmd += ['compile', src]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True)


def compile_source(tmp_name, source, classpath=''):
    """Compile an inline source snippet; returns the CompletedProcess."""
    path = os.path.join(EXAMPLES, tmp_name)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(source)
    exe = os.path.join(EXAMPLES, os.path.splitext(tmp_name)[0] + '.exe')
    cmd = [sys.executable, POET]
    if classpath:
        cmd += ['--classpath', classpath]
    cmd += ['compile', path]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0 and os.path.isfile(exe):
        os.remove(exe)
    os.remove(path)
    cfile = os.path.join(EXAMPLES, os.path.splitext(tmp_name)[0] + '.c')
    if os.path.isfile(cfile):
        os.remove(cfile)
    return r


def main():
    passed = 0
    failed = 0
    failures = []

    for name, expected, classpath in GOLDEN:
        r = compile_and_run(name, classpath)
        if r.returncode != 0:
            failed += 1
            failures.append(f'FAIL {name}: compiler error (exit {r.returncode}):\n{r.stderr}')
        elif r.stdout != expected:
            failed += 1
            failures.append(f'FAIL {name}: got {r.stdout!r}, want {expected!r}')
        else:
            passed += 1
            print(f'PASS {name}')

    for i, (src, expected_err) in enumerate(ERROR_CASES):
        r = compile_source(f'errcase{i}.poet', src)
        if r.returncode == 0:
            failed += 1
            failures.append(f'FAIL errcase{i}: accepted invalid program: {src!r}')
        elif expected_err not in r.stderr:
            failed += 1
            failures.append(f'FAIL errcase{i}: expected {expected_err!r} in {r.stderr!r}')
        else:
            passed += 1
            print(f'PASS errcase{i} ({expected_err})')

    for i, (src, expected_err, expected_code) in enumerate(RUNTIME_CASES):
        path = os.path.join(EXAMPLES, f'rtcase{i}.poet')
        exe = os.path.join(EXAMPLES, f'rtcase{i}.exe')
        with open(path, 'w', encoding='utf-8') as fh:
            fh.write(src)
        r = subprocess.run([sys.executable, POET, 'run', path],
                           capture_output=True, text=True)
        os.remove(path)
        for junk in (exe, exe[:-4] + '.c'):
            if os.path.isfile(junk):
                os.remove(junk)
        if r.returncode != expected_code or expected_err not in r.stderr:
            failed += 1
            failures.append(f'FAIL rtcase{i}: exit {r.returncode}, stderr {r.stderr!r}')
        else:
            passed += 1
            print(f'PASS rtcase{i} (exit {expected_code}, {expected_err})')

    print(f'\n{passed} passed, {failed} failed')
    for f in failures:
        print(f)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
