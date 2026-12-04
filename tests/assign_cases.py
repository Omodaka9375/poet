"""Reassignment/assignment typing conformance (part of `make verify`).

Every documented assignment rule must be enforced where the user wrote it:
  * numeric widening is legal and the C declaration widens with it (no
    silent truncation);
  * every other cross-kind assignment is a clean Pnnnn diagnostic, never
    invalid C that clang rejects.

Covers all four assignment shapes: top-level `x: v;`, top-level `x :: v;`,
function-local `x: v;`, and function-local `x :: v;`.

Run: python tests/assign_cases.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, 'build', 'assign')

# (name, source, kind, expectation)
#   kind 'run'    -> compiles+runs, stdout must equal expectation
#   kind 'diag'   -> must fail with a Pnnnn code containing the given text
CASES = [
    # numeric widening must actually widen, not truncate
    ('top_decl_widen', 'x: 5;\nx: 1.5;\nlog(x);\n', 'run', '1.5'),
    ('top_arrow_widen', 'x: 5;\nx :: 1.5;\nlog(x);\n', 'run', '1.5'),
    ('loc_decl_widen', 'f: a >\n  x: 5;\n  x: 1.5;\n  log(x);\n>;\nf(1);\n',
     'run', '1.5'),
    ('loc_arrow_widen', 'f: a >\n  x: 5;\n  x :: 1.5;\n  log(x);\n>;\nf(1);\n',
     'run', '1.5'),
    # same-kind reassignment is legal
    ('top_int_int', 'x: 5;\nx: 9;\nlog(x);\n', 'run', '9'),
    ('top_str_str', 'x: "a";\nx: "b";\nlog(x);\n', 'run', 'b'),
    ('top_list_list', 'x: (1, 2);\nx: (3, 4, 5);\nlog(len(x));\n', 'run', '3'),
    ('top_list_elem_widen', 'x: (1, 2);\nx: (1, 2.5);\nlog(len(x));\n',
     'run', '2'),
    # cross-kind assignments: clean diagnostic, no broken C
    # the ': ' form reports the generic P0400, the ':: ' form the specific
    # P0506/P0507; either is a clean diagnostic with no broken C.
    ('scalar_to_list_decl', 'x: 5;\nx: (1, 2);\nlog(x);\n', 'diag', ('P0400', 'P0506')),
    ('scalar_to_list_arrow', 'x: 5;\nx :: (1, 2);\nlog(x);\n', 'diag', 'P0506'),
    ('list_to_scalar_decl', 'x: (1, 2);\nx: 5;\nlog(len(x));\n', 'diag', ('P0400', 'P0507')),
    ('list_to_scalar_arrow', 'x: (1, 2);\nx :: 5;\nlog(len(x));\n', 'diag', 'P0507'),
    ('str_to_int_decl', 'x: "hi";\nx: 5;\nlog(x);\n', 'diag', 'P0400'),
    ('int_to_str_decl', 'x: 5;\nx: "hi";\nlog(x);\n', 'diag', 'P0400'),
    ('list_to_str_decl', 'x: "hi";\nx: (1, 2);\nlog(x);\n', 'diag', 'P0400'),
    ('str_to_list_decl', 'x: (1, 2);\nx: "hi";\nlog(len(x));\n', 'diag', 'P0400'),
    ('loc_scalar_to_list', 'f: a >\n  x: 1;\n  x: (1, 2);\n  log(len(x));\n>;\nf(1);\n',
     'diag', 'P0400'),
    ('loc_str_to_int', 'f: a >\n  x: "hi";\n  x: 5;\n  log(x);\n>;\nf(1);\n',
     'diag', 'P0400'),
]


def build_and_run(name, src):
    os.makedirs(WORK, exist_ok=True)
    poet = os.path.join(WORK, name + '.poet')
    exe = os.path.join(WORK, name + '.exe')
    with open(poet, 'w', encoding='utf-8') as fh:
        fh.write(src)
    for ext in (exe, poet.replace('.poet', '.c')):
        if os.path.exists(ext):
            os.remove(ext)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'), 'compile',
                        poet, '-o', exe, '--classpath', os.path.join(ROOT, 'lib')],
                       capture_output=True, text=True, timeout=120)
    blob = r.stdout + r.stderr
    if r.returncode != 0:
        return 'compile', blob
    rr = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    return 'run', (rr.stdout + rr.stderr)


def main():
    fails = 0
    for name, src, kind, want in CASES:
        status, blob = build_and_run(name, src)
        if kind == 'run':
            got = blob.strip() if status == 'run' else '(compile failed) ' + blob[:100]
            if status != 'run' or got != want.strip():
                print(f'FAIL {name}: wanted run {want!r}, got {got!r}')
                fails += 1
                continue
        else:  # 'diag'
            if status == 'run':
                print(f'FAIL {name}: expected {want}, but it compiled and ran'
                      f' (silently wrong)')
                fails += 1
                continue
            codes = (want,) if isinstance(want, str) else tuple(want)
            if not any(('error: [' + c + ']') in blob for c in codes):
                print(f"FAIL {name}: expected {'/'.join(codes)}, got: {blob.strip()[:120]}")
                fails += 1
                continue
            if 'clang failed' in blob:
                print(f'FAIL {name}: {want} raised but invalid C also reached clang')
                fails += 1
                continue
        print(f'PASS {name}')
    print(f'\n{fails} assignment-typing failures')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
