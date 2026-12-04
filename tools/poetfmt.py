"""Poet formatter: canonical layout for .poet files.

Style rules (matching the examples/ corpus):
  * 2-space indent per `>` block level, `>;` closes on its own line
  * `> expr;` return arrows and `> else >` continuations stay on their line
  * 2-space indent inside switch blocks, one `case` per line
  * operators spaced, `()[]{},;.` tight per C habit, declarations `x: v;`

Safety: the formatter only moves whitespace. Before writing, it re-lexes the
result and refuses unless the token stream (kind + text) is identical to the
input, so formatting cannot change what a program means.

Run:
    python tools/poetfmt.py file.poet            # print to stdout
    python tools/poetfmt.py file.poet -w         # rewrite in place
    python tools/poetfmt.py examples/*.poet -w   # batch (idempotent)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from poet import lex  # noqa: E402

STATEMENTS = {'use', 'const', 'pure', 'if', 'for', 'while', 'switch', 'struct',
              'break', 'continue'}


def sig(toks):
    return [(t.kind, t.text) for t in toks if t.kind != 'EOF']


def render(line, depth_at_start):
    """Emit one logical line (list of tokens) with canonical spacing."""
    parts = []
    depth = 0
    for i, t in enumerate(line):
        k, s = t.kind, t.text
        if k == 'STRING':
            s = '"' + s.replace('\\', '\\\\').replace('"', '\\"') \
                       .replace('\n', '\\n').replace('\t', '\\t') + '"'
        if k == 'ISTRING':
            # raw interpolation text re-quoted as written: '{' and '}' stay
            # inside the string, escapes were never decoded by the lexer.
            s = '"' + s.replace('"', '\\"') + '"'
        if i == 0:
            parts.append(s)
            prev = t
            if k == 'LPAREN':
                depth += 1
            continue
        pk, ps = prev.kind, prev.text
        space = True
        if s in (')', ']', ',', ';', '.', '>;'):
            space = False
        elif s == '(':
            space = not (pk == 'IDENT')          # len(x) vs if (
        elif s == '[':
            space = not (pk in ('IDENT', 'RPAREN', 'RBRACKET'))
        elif s == '.':
            space = False
        elif s == ':':
            space = depth > 0                     # ternary/switch: spaced
        elif s == '{':
            space = True
        elif s == '}':
            space = True
        elif ps in ('(', '[', '.'):
            space = False
        elif s in ('!', '-', '+') and (
                pk in ('LPAREN', 'LBRACKET', 'COMMA', 'COLON', 'GT', 'ASSIGN',
                       'EQ', 'NEQ', 'LT', 'LTE', 'GTE', 'ANDAND', 'OROR')
                or pk in ('MINUS', 'BANG') or depth > 0 and ps in ('(',)):
            space = False                         # unary
        elif k.startswith('KW_') and ps in ('(',):
            space = False
        if not space and parts:
            parts[-1] = parts[-1].rstrip() + s
        else:
            parts.append((' ' if space else '') + s)
        if s == '(' or s == '[':
            depth += 1
        elif s == ')' or s == ']':
            depth -= 1
        prev = t
    text = ''.join(parts).strip()
    # 'point { 3, 4 }' -> '{ ' and ' }' spacing already handled; tidy doubles
    while '  ' in text:
        text = text.replace('  ', ' ')
    return '  ' * depth_at_start + text if text else '  ' * depth_at_start


def format_source(src, name='<src>'):
    toks = [t for t in lex(src, name) if t.kind != 'EOF']
    want = sig(toks)

    out = []
    indent = 0
    line = []           # tokens for the line being built
    brace_stack = []    # 'switch' | 'struct'
    close_after = False  # a '>' return arrow opened this line

    def flush(ind=None):
        nonlocal line
        if line:
            out.append(render(line, indent if ind is None else ind))
        line = []

    i = 0
    while i < len(toks):
        t = toks[i]
        k, s = t.kind, t.text
        nxt = toks[i + 1] if i + 1 < len(toks) else None

        if k == 'GT' and nxt is not None and nxt.text == ';':
            i += 2
            indent = max(0, indent - 1)
            if line:
                flush()
            out.append('  ' * indent + '>;')
            continue

        if k == 'GT':
            if nxt is not None and nxt.kind in ('KW_ELSE', 'KW_ELIF'):
                indent = max(0, indent - 1)
                if line:
                    flush()
                # '> else >' stays one line; the following '>' reopens
                line = [t, nxt]
                i += 2
                continue
            if not line:
                # return arrow '> expr;' at line start. The parser lets a bare
                # '>' terminate the enclosing block, so indent after it drops.
                line = [t]
                close_after = True
                i += 1
                continue
            if line:
                line.append(t)
                flush()
                indent += 1
                i += 1
                continue
            line = [t]
            i += 1
            continue

        if k == 'SEMI':
            line.append(t)
            flush()
            if close_after:
                indent = max(0, indent - 1)
                close_after = False
            i += 1
            continue

        if k == 'LBRACE':
            if nxt is not None and nxt.kind == 'KW_CASE':
                line.append(t)
                flush()
                indent += 1
                brace_stack.append('switch')
                i += 1
                continue
            line.append(t)
            brace_stack.append('struct')
            i += 1
            continue

        if k == 'RBRACE':
            kind = brace_stack.pop() if brace_stack else 'struct'
            if kind == 'switch':
                indent = max(0, indent - 1)
                flush()
                out.append('  ' * indent + '}')
            else:
                line.append(t)
            i += 1
            continue

        if s == 'case' and (k.startswith('KW') or k == 'IDENT'):
            if line:
                flush()
            line = [t]
            i += 1
            continue

        if k.startswith('KW_') and s in STATEMENTS and line:
            flush()

        line.append(t)
        i += 1

    flush()
    result = '\n'.join(out) + '\n' if out else ''
    got = sig(lex(result, name + '.fmt'))
    if got != want:
        # first divergence, for the report
        for a, b in zip(want, got):
            if a != b:
                raise RuntimeError(f'token stream changed: {a} -> {b}')
        raise RuntimeError('formatter changed the token stream (length differs)')
    return result


def main():
    args = sys.argv[1:]
    write = '-w' in args
    files = [a for a in args if a != '-w']
    if not files:
        print('usage: python tools/poetfmt.py file.poet [-w]', file=sys.stderr)
        sys.exit(1)
    bad = 0
    for f in files:
        with open(f, encoding='utf-8') as fh:
            src = fh.read()
        try:
            out = format_source(src, f)
        except Exception as e:
            print(f'error: {f}: {e}', file=sys.stderr)
            bad += 1
            continue
        if write:
            if out != src:
                with open(f, 'w', encoding='utf-8') as fh:
                    fh.write(out)
                print(f'formatted {f}')
        else:
            sys.stdout.write(out)
    sys.exit(1 if bad else 0)


if __name__ == '__main__':
    main()
