#!/usr/bin/env python3
"""Poet golden test suite.

Runs the compiler on examples/ and compares stdout byte-for-byte against
expected values. Error-path cases must fail with a located diagnostic and
exit code 2. Runtime-error cases must exit 1 with a stderr message.

Run:  python tests/run_tests.py   (or: make test)
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
POET = os.path.join(ROOT, 'poet.py')
POEM = os.path.join(ROOT, 'poem.py')
EXAMPLES = os.path.join(ROOT, 'examples')

GOLDEN = [
    # (file, expected stdout, classpath)
    ('hello.poet', 'Hello World\n', ''),
    ('fib.poet', '225851433717\n', ''),
    ('fib100.poet', '354224848179261915075\n', ''),
    ('factorial.poet', '3628800\n', ''),
    ('consts.poet', '16\n', ''),
    ('lists.poet', '14\n5\n2\n3\n', ''),
    ('index.poet', '10\n30\n99\n139\n', ''),
    ('strings.poet', 'Hello World Again!\n', ''),
    ('strtest.poet', '42 items\nrate=2.5\nok=true\n1764 squares\n', ''),
    ('imports.poet', '81\n', 'lib'),
    ('constref.poet', '10\n', ''),
    ('dynlist.poet', '0\n5\n10\n50\n15\n6\n50\n5\n20\n4\n95\n999\n10\n', ''),
    ('struct1.poet', '3\n4\n7\n7\n99\n8464\n', ''),
    # len("Hello World") is 11; the old value 8 was sizeof(char*) leaking
    # through the fallback branch instead of a real string length.
    ('strings2.poet',
     '11\n6\n-1\nHello\nWorld\ntrue\nfalse\ntrue\ntrue\ntrue\nHello World!\n5x\n', ''),
    ('loops.poet', '0\n1\n2\n-1\n1\n3\n5\n7\n9\n', ''),
    ('elif1.poet', 'two\nhit 5\n', ''),
    ('fnval.poet', '10\n15\n', ''),
    ('mapfilter.poet', '2\n10\n1\n3\n', ''),
    ('result.poet', '5\ndivide by zero\n', ''),
    # identifiers that collide with C keywords (variables, params, statics,
    # struct fields) must emit as poet_<name> at every reference.
    ('cnames.poet', '11\n3\n9\n3\n', ''),
    # functions may read and write non-static globals (list/scalar/string).
    ('globals.poet', '10\n30\n9\n120\n121\n4\n4\n', ''),
    # "...{expr}..." string interpolation lowers to str() + concat; stored
    # interpolated strings must stay valid after later appends (the scratch
    # buffer reserves the terminating NUL for every string it hands out).
    ('interp.poet',
     'Hello World!\nthe answer is 42 items\nrate=2.5\nok=true\n50!\n'
     'count=3, first=1, total=6\n9 squared = 81\n[wrapped]\n'
     'interpolation is just str() + concat: 42 ok\n'
     'value is 84\nstored: value is 84\n', ''),
    # pmap/preduce: pure kernels over lists (parallel C wrappers)
    ('threads1.poet', '2\n10\n15\n', ''),
    # kernels over push-refined lists: the element type is still Any while
    # top-level initializers are checked, so these sites are re-run after
    # the statements refine it (regression for P1210 on pmap(id_, vals))
    ('kernels.poet', 'x\n3\n60\n20\n', ''),
    # mixed kernel pairs: scalar<->struct and scalar<->string pmap, with
    # struct field types inferred from literals (string fixup path)
    ('stmaps.poet',
     '9\n5\n7\nitem 7\nitem 9\n4\n5\nr2\n30\nitem 13\nr1\nr3\n', ''),
    # mixed preduce: struct list -> scalar/string accumulators (zero
    # seed, run on the calling thread); struct accs annotate their param
    ('stred.poet', '9\n-3\n12\n.1.3.5\n', ''),
    # docs examples: parallel prime filter, classroom stats over every
    # kernel direction, namespaced imports
    ('sieve.poet', '25\n2\n97\n', ''),
    ('gradeavg.poet',
     '91\n66\n320\nbo\n83\nana: 91, bo: 78, cy: 85, dee: 66\n', ''),
    ('ns.poet', '49\n', ''),
    # spawn/join: a task with a deep-copied list argument runs on its own
    # thread; join returns the task's result
    ('threads2.poet', '55\n', ''),
    # Float and String pmap/preduce kernels (mapped strings are copied out
    # of the kernel thread's pool before the result list is handed back)
    ('threads3.poet', '1\n4\n20\na\nccc\nccc\n', ''),
    # struct pmap/preduce kernels (pmap over struct list, fold with a
    # struct accumulator)
    ('threads3b.poet', '1\n4\n20\na\nccc\nccc\n30\n40\n4\n6\n', ''),
    # pfilter over Int, Float, String lists (parallel predicate)
    ('threads4.poet', '3\n2\n4\n2\n4.5\n1\napple\n', ''),
    # pfilter over a struct list
    ('threads5.poet', '3\n1\n3\n', '')
]

ERROR_CASES = [
    # (source, expected diagnostic substring)
    ('x: 1;\ny: "a" + 2;\n', "operator '+' cannot be applied to String and Int"),
    ('x: 1;\nconst c: x;\n', "const 'c' depends on non-constant 'x'"),
    ('const a: b;\nconst b: a;\n', 'cyclic dependency: a -> b -> a'),
    ('pure bad: x >\n  log(x);\n>;\nbad(1);\n', "declared pure but it calls the non-pure builtin log()"),
    # kernel touches a global through an index: must be rejected (was a
    # silent data race, see bench/attack1b_write_shared.poet)
    ('shared: (1, 2, 3);\npure bad: x >\n  shared[0] + x;\n>;\npmap(bad, (1, 2));\n',
     "declared pure but it reads the non-constant variable 'shared'"),
    ('shared: (1, 2, 3);\npure bad: x >\n  shared[0] :: shared[0] + 1;\n  x;\n>;\npmap(bad, (1, 2));\n',
     "declared pure but it assigns the external variable 'shared'"),
    ('g: 5;\npure bad: x >\n  g :: g + 1;\n  x;\n>;\npmap(bad, (1, 2));\n',
     "declared pure but it assigns the external variable 'g'"),
    ('x: 1;\nconst x: 2;\n', "'x' is already declared"),
    ('log(nothing);\n', "variable 'nothing' is undefined"),
    ('log(missing(1));\n', "function 'missing' is undefined"),
    ('const nums: (10, 20, 30);\nlog(nums[5]);\n', 'index 5 out of bounds for list of length 3'),
    ('sumall: const xs, n >\n  xs[0] :: 7;\n  0;\n>;\ndata: (1, 2, 3, 4);\nlog(sumall(data, 4));\n',
     "cannot modify elements of const list 'xs'"),
    ('x!: (1, 2);\npush(x, 3);\n', "cannot push into a static (x!:) list 'x'"),
    ('const c: (1, 2);\npush(c, 3);\n', "cannot push into a const list 'c'"),
    ('f: xs >\n  push(xs, 1);\n  0;\n>;\nd: (1, 2);\nlog(f(d));\n',
     "cannot push into list parameter 'xs'"),
    ('pure bad: x >\n  s: ();\n  push(s, 1);\n  s;\n>;\n',
     "declared pure but it calls the non-pure builtin push()"),
    ('a: 1;\nb: (1, 2);\na :: b;\n', "cannot assign a list to 'a'"),
    ('point: struct { x, y };\np: point { 1, 2 };\np.z :: 5;\n',
     "struct 'point' has no field 'z'"),
    ('point: struct { x, y };\np: point { 1 };\n',
     "struct 'point' expects 2 value(s), got 1"),
    ('p: point { 1, 2 };\n', "unknown struct 'point'"),
    ('s: "abc";\nn: 1;\nlog(s + n);\n', "operator '+' cannot be applied to String and Int"),
    ('s: "abc";\nlog(find(s, 1));\n', 'find() expects two strings'),
    ('s: "abc";\nlog(slice(s, 0, "x"));\n', 'slice() indexes must be Int'),
    ('n: 5;\nlog(len(n));\n', 'len() expects a list or string'),
    ('if (1 > 0) >\n  break;\n>;\n', 'break outside a loop'),
    ('if (1 > 0) >\n  continue;\n>;\n', 'continue outside a loop'),
    ('n: 3;\nswitch (n) {\ncase 1: >\n  log(1);\n>;\ncase "x": >\n  log(2);\n>;\n};\n',
     'case value type String does not match subject type Int'),
    ('apply: f, v >\n  f(v);\n>;\nlog(apply(nofn, 5));\n', "variable 'nofn' is undefined"),
    ('use "nsmod.poet" as sh;\nlog(sh.secret(7));\n', "'sh.secret' is not exported"),
    ('twice: x >\n  x * 2;\n>;\napply: f, v >\n  f(v);\n>;\nlog(apply(twice, 5, 6));\n',
     "expects 2 argument(s), got 3"),
]

RUNTIME_CASES = [
    ('log(1/0);\n', 'division by zero', 1),
    ('nums: (10, 20, 30);\ni: 5;\nlog(nums[i]);\n', 'index 5 out of bounds', 1),
    ('nums: (10, 20, 30);\nlog(nums[5]);\n', 'index 5 out of bounds', 1),
    ('nums: ();\npop(nums);\n', 'pop from an empty list', 1),
    ('nums: ();\nremove(nums, 0);\n', 'index 0 out of bounds', 1),
    ('divide: a, b >\n  if (b == 0, fail("div") : ok(a / b));\n>;\nr: divide(1, 0);\nv: unwrap(r);\nlog(v);\n',
     'unwrap of a failed result: div', 1),
]

POEM_CASES = [
    # (poem source, expected stdout)
    ('[Who] [are] You (5, 56)?\n', 'You are number 61\n'),
    ('Roses [are] red, Sky [is] blue.\n[cause] Roses [are] [few], Sky [is] [one].\n',
     '3\n1\n'),
]


def compile_and_run(name, classpath, run=True):
    src = os.path.join(EXAMPLES, name)
    exe = os.path.join(EXAMPLES, os.path.splitext(name)[0] + '.exe')
    cmd = [sys.executable, POET]
    if classpath:
        cmd += ['--classpath', classpath]
    cmd += ['run' if run else 'compile', src]
    if run:
        return subprocess.run(cmd, capture_output=True, text=True)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        return r
    return subprocess.run([exe], capture_output=True, text=True)


def compile_source(tmp_name, source, extra_files=None):
    path = os.path.join(EXAMPLES, tmp_name)
    with open(path, 'w', encoding='utf-8') as fh:
        fh.write(source)
    written = []
    for fname, content in (extra_files or {}).items():
        fpath = os.path.join(EXAMPLES, fname)
        with open(fpath, 'w', encoding='utf-8') as fh:
            fh.write(content)
        written.append(fpath)
    exe = os.path.join(EXAMPLES, os.path.splitext(tmp_name)[0] + '.exe')
    r = subprocess.run([sys.executable, POET, 'compile', path],
                       capture_output=True, text=True)
    for junk in (exe, exe[:-4] + '.c', path) + tuple(written):
        if os.path.isfile(junk):
            os.remove(junk)
    return r


def run_poem_case(source):
    poem_file = os.path.join(EXAMPLES, 'poemcase.poem')
    poet_file = os.path.join(EXAMPLES, 'poemcase.poet')
    with open(poem_file, 'w', encoding='utf-8') as fh:
        fh.write(source)
    r1 = subprocess.run([sys.executable, POEM, poem_file, '--emit-std'],
                        capture_output=True, text=True, cwd=ROOT)
    if r1.returncode != 0:
        return r1
    with open(poet_file, 'w', encoding='utf-8') as fh:
        fh.write(r1.stdout)
    r2 = subprocess.run([sys.executable, POET, '--classpath', ROOT,
                         'run', poet_file], capture_output=True, text=True)
    for junk in (poem_file, poet_file,
                 os.path.join(EXAMPLES, 'poemcase.c'),
                 os.path.join(EXAMPLES, 'poemcase.exe')):
        if os.path.isfile(junk):
            os.remove(junk)
    return r2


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
        extra = None
        if 'nsmod.poet' in src:
            extra = {'nsmod.poet': 'pub square: x >\n  x * x;\n>;\nsecret: x >\n  x * 100;\n>;\n'}
        r = compile_source(f'errcase{i}.poet', src, extra_files=extra)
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
        for junk in (path, exe, exe[:-4] + '.c'):
            if os.path.isfile(junk):
                os.remove(junk)
        if r.returncode != expected_code or expected_err not in r.stderr:
            failed += 1
            failures.append(f'FAIL rtcase{i}: exit {r.returncode}, stderr {r.stderr!r}')
        else:
            passed += 1
            print(f'PASS rtcase{i} (exit {expected_code}, {expected_err})')

    for i, (src, expected) in enumerate(POEM_CASES):
        r = run_poem_case(src)
        if r.returncode != 0:
            failed += 1
            failures.append(f'FAIL poemcase{i}: exit {r.returncode}: {r.stderr}')
        elif r.stdout != expected:
            failed += 1
            failures.append(f'FAIL poemcase{i}: got {r.stdout!r}, want {expected!r}')
        else:
            passed += 1
            print(f'PASS poemcase{i}')

    print(f'\n{passed} passed, {failed} failed')
    for f in failures:
        print(f)
    sys.exit(1 if failed else 0)


if __name__ == '__main__':
    main()
