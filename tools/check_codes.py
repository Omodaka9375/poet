"""Diagnostic code coverage checker (part of `make test`).

Two static guarantees, computed from the compiler source itself so that they
hold even for messages that are hard to reach with a valid program (another
check fires first):

1. no-uncoded-message: every `raise PoetError(...)` resolves to a real code,
   never the fallback bucket;
2. no-dead-rule: every rule in diagnostics.RULES matches at least one real
   message in the compiler.

The user-facing "one program per code" conformance suite is tests/diag_cases.py;
this checker covers the long tail.

Run:  python tools/check_codes.py
"""
import ast
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from diagnostics import RULES, lookup  # noqa: E402

BUCKET = {'P0999', 'P0299', 'P0199'}

# Representative values, so f-string messages look like the real thing.
SAMPLES = {
    't': 'Int', 'left': 'Int', 'right': 'Float', 'op': '+', 'c': 'Int',
    'bt': 'Int', 'it': 'Int', 'vt': 'String', 'lt': 'List', 'elem': 'Int',
    'e': 'Float', 'p_ty': 'String', 'idx': '5', 'length': '3', 'ot': 'Int',
    'st': 'Int', 'sname': 'point', 'name': 'x', 'd': 'y', 'path': 'missing.poet',
    'alias': 'm', 'errors': ['the body calls log()'], 'a': 'String', 'b': 'Int',
    'existing': 'Int', 'fn': 'f', 'f': 'f', 'cyc': 'a -> b -> a', 'd': 'y',
    'what': 'push into', 'ty': 'Void', 'x': 'x', 'func': 'log',
}
FIELD_ALIASES = {
    'field': "'x'", 'name': "'x'", 'var': "'x'", 'fname': "'f'", 'func': 'log',
    'sname': 'point', 's': "'p'",
}


def resolve(node):
    """Best-effort value of a format field as it would print at runtime."""
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return SAMPLES.get(node.id, 'Int')
    if isinstance(node, ast.Attribute):
        return FIELD_ALIASES.get(node.attr, SAMPLES.get(node.attr, 'Int'))
    if isinstance(node, ast.Call):
        return '2' if isinstance(node.func, ast.Name) and node.func.id == 'len' else '2'
    if isinstance(node, ast.BinOp):
        return resolve(node.left) + resolve(node.right)
    if isinstance(node, ast.IfExp):
        return resolve(node.body)
    if isinstance(node, ast.FormattedValue):
        return resolve(node.value)
    if isinstance(node, ast.JoinedStr):
        return ''.join(resolve(v) if isinstance(v, ast.Constant) else resolve(v.value)
                       for v in node.values)
    if isinstance(node, ast.Subscript):
        return 'Int'
    return 'Int'


def render(node):
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else resolve(v.value)
                       for v in node.values)
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return render(node.left) + render(node.right)
    if isinstance(node, ast.FormattedValue):
        return resolve(node.value)
    return ''


def main():
    src = open(os.path.join(ROOT, 'poet.py'), encoding='utf-8').read()
    tree = ast.parse(src)

    sites = []  # (lineno, message)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = node.func.id if isinstance(node.func, ast.Name) else \
            getattr(node.func, 'attr', '')
        if fname != 'PoetError' or not node.args:
            continue
        msg = render(node.args[0])
        if msg:
            sites.append((node.lineno, msg))

    uncoded, used = [], set()
    for line, msg in sites:
        code, _ = lookup(msg)
        if code in BUCKET:
            uncoded.append((line, msg))
        for pat, c, _h in RULES:
            if re.search(pat, msg, re.DOTALL):
                used.add(c)

    unused = {c for _p, c, _h in RULES if c not in BUCKET} - used
    bad = False
    if uncoded:
        bad = True
        print(f'{len(uncoded)} messages of {len(sites)} resolve to no stable code:')
        for line, msg in uncoded:
            print(f'  poet.py:{line}  {msg[:110]}')
    if unused:
        bad = True
        print('unused rules (no message matches them): ' + ', '.join(sorted(unused)))

    print(f'{len(sites)} raise sites, {len(uncoded)} uncoded, {len(unused)} unused rules')
    if bad:
        sys.exit(1)


if __name__ == '__main__':
    main()
