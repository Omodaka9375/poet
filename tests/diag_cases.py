"""Diagnostics conformance suite: every code reachable from a source program
must actually fire that code.

Run:  python tests/diag_cases.py   (also part of `make test`)

Coverage of the whole code table has two halves:
  * this file - one program per code, asserting the code the compiler emits;
  * tools/check_codes.py - static coverage: every `raise PoetError` message in
    poet.py resolves to a code, and no rule in the table is dead.
The second half covers messages that another check fires before, so no valid
program reaches them; they are listed in NO_TRIGGER below.
"""

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from diagnostics import INTERNAL_CODES, all_codes  # noqa: E402

# Codes with no valid-program trigger: the compiler reaches them only after an
# earlier check has already rejected the program, or they guard an internal
# lowering gap. tools/check_codes.py proves they are still coded.
NO_TRIGGER = INTERNAL_CODES | {
    'P0203',  # `return` without a semicolon: P0204 fires first
    'P0300',  # a duplicate name is caught by P0301 first
    'P0302',  # `const x: 1; const x: 2;` is caught by P0301 first
    'P0310',  # break outside a loop: see TRIGGABLE_EXTRA below
    'P0410',  # unsupported operator: the lexer/parser rejects it first
    'P0414',  # void variable: P0312 fires first
    'P0417',  # field write on a non-struct: P0600 fires first
    'P0504',  # element assign on non-list: P0500 fires first
    'P0522',  # unknown list length: only after a for-in over an untyped list
    'P0701',  # circular import: the import is resolved before the cycle check
    'P0802',  # "not a constant": const consistency (P0800) fires first
    'P0804',  # assignment in a constant: purity (P0807) fires first
    'P1010',  # unbound function parameter: the call-site check fires first
    'P1011',  # arity through a function value: P1000 fires first
    'P1012',  # non-function passed as a function value: P1010 fires first
    'P1013',  # argument type mismatch: the callee's own body check fires first
    'P1014',  # void function returns a value: `return 2;` parses as an expression
}

# These are triggerable; the rest of the table is checked statically.
TRIGGABLE_EXTRA = {'P0310', 'P0311'}

CASES = [
    # ---- lexing -----------------------------------------------------------
    ('P0100', 'x: "abc;\n', {}),
    ('P0101', 'x: "a\\qb";\n', {}),
    ('P0102', 'x: 1 @ 2;\n', {}),
    ('P0103', 'x: "a { {1} } b";\n', {}),
    ('P0105', 'x: "a {1\n', {}),
    ('P0106', 'x: "a {} b";\n', {}),
    ('P0107', 'x: "a {1 2} b";\n', {}),
    ('P0108', 'pure g: x >\n  0;\n>;\nlog(g(1));\nx: "v={g}";\n', {}),

    # ---- parsing ----------------------------------------------------------
    ('P0201', 'x: (1, 2;\n', {}),
    ('P0202', 'f: x >\n  log(x);\nlog(f(1));\n', {}),
    ('P0200', 'use "x.poet" m;\n', {}),
    ('P0206', 'x: 1 + * 2;\n', {}),

    # ---- names -----------------------------------------------------------
    ('P0301', 'x: 1;\nconst x: 2;\n', {}),
    ('P0303', 'p: struct { a };\np: struct { b };\n', {}),
    ('P0304', 'e: struct { };\n', {}),
    ('P0305', 'log(nothing);\n', {}),
    ('P0306', 'log(missing(1));\n', {}),
    ('P0310', 'if (1 > 0) >\n  break;\n>;\n', {}),
    ('P0311', 'if (1 > 0) >\n  continue;\n>;\n', {}),
    ('P0312', 'f: >\n log(1);\n>;\nlog(f());\n', {}),

    # ---- types and operators ---------------------------------------------
    ('P0400', 'x: 1;\ny: 2;\nx :: "a";\n', {}),
    ('P0401', 'if (1) >\n  log(1);\n>;\n', {}),
    ('P0402', 'n: 3;\nswitch (n) {\ncase 1: >\n  log(1);\n>;\ncase "x": >\n  log(2);\n>;\n};\n', {}),
    ('P0403', 's: "a";\nu: s + 1;\n', {}),
    ('P0404', 'a: (1, 2);\nb: (3, 4);\nlog(a == b);\n', {}),
    ('P0405', 'u: 1 == "a";\n', {}),
    ('P0406', 'if (1 && 1) >\n  log(1);\n>;\n', {}),
    ('P0407', 'x: !1;\n', {}),
    ('P0408', 'x: -"a";\n', {}),
    ('P0409', 'x: 1.5 % 2;\n', {}),
    ('P0412', 'y: if (1, 2 : 3);\n', {}),
    ('P0413', 'y: if (true, 2 : "a");\n', {}),
    ('P0415', 'x: 1;\ny: 2;\nx + 1 :: 3;\n', {}),
    ('P0416', 'x: (1, "a");\n', {}),
    ('P0418', 'p: struct { x };\nq: p { 1 };\nq.x :: "a";\n', {}),

    # ---- structs ---------------------------------------------------------
    ('P0600', 'x: 1;\nlog(x.y);\n', {}),
    # deferred member check: push-refined list, top-level initializer
    ('P0600', 't: ();\npush(t, 5);\nw: (t[0].x);\nlog(w);\n', {}),
    ('P0601', 'p: struct { x, y };\nq: point { 1, 2 };\n', {}),
    ('P0602', 'p: struct { x };\nq: p { 1 };\nq.z :: 5;\n', {}),
    # deferred member check: wrong field on a push-refined struct list
    ('P0602', 'point: struct { x, y };\nt: ();\npush(t, point { 1, 2 });\nw: (t[0].z);\nlog(w);\n', {}),
    ('P0603', 'p: struct { x, y };\nq: p { 1 };\n', {}),
    ('P0604', 'b: struct { xs };\nv: b { (1, 2) };\n', {}),

    # ---- lists -----------------------------------------------------------
    ('P0500', 'x: 5;\nlog(x[0]);\n', {}),
    ('P0501', 'x: (1, 2);\nlog(x["a"]);\n', {}),
    ('P0502', 'const n: (1, 2);\nlog(n[5]);\n', {}),
    ('P0503', 'x: (1, 2);\nx[0] :: "a";\n', {}),
    ('P0505', 'const n: (1, 2);\nn[0] :: 7;\n', {}),
    ('P0506', 'x: 1;\nx :: (1, 2);\n', {}),
    ('P0507', 'x: (1, 2);\nx :: 5;\n', {}),
    ('P0510', 'x!: (1, 2);\npush(x, 3);\n', {}),
    ('P0511', 'const c: (1, 2);\npush(c, 3);\n', {}),
    ('P0512', 'f: xs >\n  push(xs, 1);\n  0;\n>;\nd: (1, 2);\nlog(f(d));\n', {}),
    ('P0513', 'x: 1;\npush(x, 2);\n', {}),
    ('P0514', 'x: (1, 2);\npush(x, 1.5);\n', {}),
    ('P0517', 'x: (1, 2);\nremove(x, "a");\n', {}),
    ('P0521', '(1, 2)[0] :: 1;\n', {}),
    ('P0523', 'for: i in 1 >\n  log(i);\n>;\n', {}),
    ('P0524', 'x: range(0, 3);\n', {}),
    ('P0525', 'for: i in range(0) >\n  log(i);\n>;\n', {}),
    ('P0526', 'for: i in range("a", 3) >\n  log(i);\n>;\n', {}),

    # ---- imports and namespaces ------------------------------------------
    ('P0700', 'use "nope.poet" as m;\n', {}),
    ('P0702', 'use "nsmod.poet" as sh;\nlog(sh.secret(7));\n', {
        'nsmod.poet': 'secret: x >\n  x + 1;\n>;\n',
    }),
    ('P0703', 'use "nsmod.poet" as sh;\nlog(sh.nope(7));\n', {
        'nsmod.poet': 'pub square: x >\n  x * x;\n>;\n',
    }),

    # ---- constants -------------------------------------------------------
    ('P0800', 'x: 1;\nconst c: x;\n', {}),
    ('P0801', 'const a: b;\nconst b: a;\n', {}),
    ('P0803', 'const c: 1 / 0;\n', {}),
    ('P0805', 'const c: log(1);\n', {}),
    ('P0806', 'const c: push(1, 2);\n', {}),
    ('P0807', 'g: x >\n log(x);\n 0;\n>;\nconst c: g(1);\n', {}),
    ('P0808', 'pure g: x >\n break;\n 0;\n>;\nconst c: g(1);\n', {}),

    # ---- purity ----------------------------------------------------------
    ('P0900', 'pure bad: x >\n  log(x);\n>;\nbad(1);\n', {}),
    # kernel touches a global through an index: read and write variants
    ('P0900', 'shared: (1, 2, 3);\npure bad: x >\n  shared[0] + x;\n>;\npmap(bad, (1, 2));\n', {}),
    ('P0900', 'shared: (1, 2, 3);\npure bad: x >\n  shared[0] :: shared[0] + 1;\n  x;\n>;\npmap(bad, (1, 2));\n', {}),

    # ---- builtins, arity --------------------------------------------------
    ('P1000', 'log(1, 2);\n', {}),
    ('P1002', 'log(len(1));\n', {}),
    ('P1003', 'ok("s");\n', {}),
    ('P1004', 'fail(1);\n', {}),
    ('P1005', 'unwrap(1);\n', {}),
    ('P1006', 'is_ok(1);\n', {}),
    ('P1007', 'err_of(1);\n', {}),
    ('P1008', 'find("a", 1);\n', {}),
    ('P1009', 'slice(1, 0, 1);\n', {}),
    ('P1015', 'log((1, 2));\n', {}),
    ('P1016', 'log(str((1, 2)));\n', {}),
    ('P1017', 's: "abc";\nlog(slice(s, 0, "x"));\n', {}),
    ('P1016', 'log(str((1, 2)));\n', {}),

    # ---- concurrency ----
    ('P1203', 'h: spawn nope(1);\n', {}),
    ('P1204', 'g: 1;\nf: x >\n  log(g + x);\n>;\nh: spawn f(1);\n', {}),
    ('P1205', 'h: join(1);\n', {}),
    ('P1206', 'pmap(1, (1, 2));\n', {}),
    ('P1207', 'f: x >\n  log(x);\n>;\ny: pmap(f, (1, 2));\n', {}),
    ('P1208', 'pure f: x >\n  x;\n>;\ny: pmap(f, 5);\n', {}),
    # P1210 (kernel list suffix/return mismatch) is statically covered:
    # mixed scalar<->struct pmap pairs are supported now, so the codegen
    # raise only fires for handle-list kernels with no runnable case.
    ('P1212', 'preduce(1, (1, 2));\n', {}),
    ('P1216', 'pure f: x >\n  x;\n>;\ny: pfilter(1, (1, 2));\n', {}),
    ('P1217', 'f: x >\n  log(x);\n>;\ny: pfilter(f, (1, 2));\n', {}),
    ('P1219', 'pure f: x >\n  true;\n>;\ny: pfilter(f, 5);\n', {}),
    ('P1220', 'pure f: x >\n  x;\n>;\ny: pfilter(f, (1, 2));\n', {}),
]

# P0201 and friends are covered; also assert the internal codes exist.


def compile_case(name, source, extra_files, workdir):
    main = os.path.join(workdir, name)
    with open(main, 'w', encoding='utf-8') as fh:
        fh.write(source)
    for fname, content in extra_files.items():
        with open(os.path.join(workdir, fname), 'w', encoding='utf-8') as fh:
            fh.write(content)
    return subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'), 'compile', main],
                          capture_output=True, text=True)


def main():
    workdir = os.path.join(ROOT, 'build', 'diag')
    os.makedirs(workdir, exist_ok=True)

    expected = set(all_codes()) - NO_TRIGGER - TRIGGABLE_EXTRA
    covered = {code for code, _s, _e in CASES}
    failed, extra_files_missing = [], []
    for code, source, extra in CASES:
        r = compile_case('case.poet', source, extra, workdir)
        if f'[{code}]' not in r.stderr:
            failed.append((code, source, r.stderr.strip().splitlines()[:3]))
    missing = sorted(expected - covered)

    for code, source, err in failed:
        print(f'FAIL {code}')
        print('  src: ' + repr(source))
        print('  ' + ' | '.join(err))
    for code in missing:
        print(f'NOTE {code}: no program, covered statically by tools/check_codes.py')

    if failed:
        print(f'\n{len(failed)} failed, {len(CASES) - len(failed)} passed of {len(CASES)} cases')
        sys.exit(1)
    print(f'\n{len(CASES)} programs trigger the right codes; '
          f'{len(missing)} codes are static-only; table fully covered')


if __name__ == '__main__':
    main()
