#!/usr/bin/env python3
"""Poet compiler: lexer -> LL(1) parser -> semantic analysis -> C codegen.

See DESIGN.md for the frozen specification. Stdlib only.

Usage:
    python poet.py compile <file.poet> [--run] [-o <exe>] [--keep-c]
    python poet.py run <file.poet>
"""

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field

from diagnostics import lookup as _lookup_code

# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------

_CURRENT_SOURCE = {'file': None, 'lines': None}
_FILE_CACHE = {}


def set_current_source(path, text):
    """Remember the main source so diagnostics can quote the offending line."""
    _CURRENT_SOURCE['file'] = os.path.abspath(path)
    _CURRENT_SOURCE['lines'] = text.splitlines()


def _source_lines(path):
    if path is None:
        return _CURRENT_SOURCE['lines']
    ap = os.path.abspath(path)
    if ap == _CURRENT_SOURCE['file']:
        return _CURRENT_SOURCE['lines']
    lines = _FILE_CACHE.get(ap)
    if lines is None:
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                lines = fh.read().splitlines()
        except OSError:
            lines = None
        _FILE_CACHE[ap] = lines
    return lines


def source_snippet(path, line, col, width=76):
    """Quote the source line the error points at, with a caret. None if unknown."""
    if not line or line < 1:
        return None
    lines = _source_lines(path)
    if not lines or line > len(lines):
        return None
    text = lines[line - 1]
    if len(text) > width:
        left = max(0, (col or 1) - width // 2)
        text = text[left:left + width]
        if left:
            text = '...' + text
    marker = f'{line:>4} | '
    pad = ' ' * len(marker)
    out = [marker + text]
    if col and col >= 1:
        caret = max(1, col) - 1
        ruler = pad + ' ' * min(caret, max(0, len(text) - 1)) + '^'
        out.append(ruler)
    return out


class PoetError(Exception):
    """A compile-time diagnostic carrying a stable `Pnnnn` code (see diagnostics.py)."""

    def __init__(self, message, file=None, line=None, col=None, kind='semantic'):
        super().__init__(message)
        # tolerate (message, line, col, kind) call style: ints mean line/col
        if isinstance(file, int):
            file, line, col = None, file, line
        self.message = message
        self.file = file
        self.line = line
        self.col = col
        self.kind = kind
        self.code, self.hint = _lookup_code(message, kind)

    def __str__(self):
        loc = ''
        if self.file:
            loc = self.file
            if self.line is not None:
                loc += f':{self.line}'
                if self.col is not None:
                    loc += f':{self.col}'
        head = (loc + ': ') if loc else ''
        parts = [f'{head}error: [{self.code}] {self.message}']
        if self.hint:
            parts.append('  note: ' + self.hint)
        snippet = source_snippet(self.file, self.line, self.col)
        if snippet:
            parts.extend(snippet)
        return '\n'.join(parts)



# ---------------------------------------------------------------------------
# lexer
# ---------------------------------------------------------------------------

KEYWORDS = {
    'use': 'KW_USE', 'const': 'KW_CONST', 'pure': 'KW_PURE',
    'if': 'KW_IF', 'else': 'KW_ELSE', 'for': 'KW_FOR', 'in': 'KW_IN',
    'while': 'KW_WHILE', 'true': 'KW_TRUE', 'false': 'KW_FALSE',
    'struct': 'KW_STRUCT', 'break': 'KW_BREAK', 'continue': 'KW_CONTINUE',
    'elif': 'KW_ELIF', 'switch': 'KW_SWITCH', 'case': 'KW_CASE',
    'pub': 'KW_PUB',
    'spawn': 'KW_SPAWN',
    'extern': 'KW_EXTERN',
}

ESCAPES = {'n': '\n', 't': '\t', '"': '"', '\\': '\\', 'r': '\r', '{': '{', '}': '}', '$': '$'}


@dataclass
class Token:
    kind: str
    text: str
    line: int
    col: int


def lex(src, file):
    tokens = []
    i = 0
    line = 1
    col = 1
    n = len(src)
    while i < n:
        c = src[i]
        if c == '\n':
            line += 1
            col = 1
            i += 1
            continue
        if c in ' \t\r':
            col += 1
            i += 1
            continue
        if c == '/' and src[i:i + 2] == '//':
            while i < n and src[i] != '\n':
                i += 1
                col += 1
            continue

        start_line = line
        start_col = col

        if c.isdigit():
            m = re.match(r'[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?', src[i:])
            text = m.group(0)
            i += len(text)
            col += len(text)
            kind = 'INT' if '.' not in text and 'e' not in text and 'E' not in text else 'FLOAT'
            tokens.append(Token(kind, text, start_line, start_col))
            continue
        if c == '"':
            # pre-scan: an unescaped '{' before the closing quote makes this
            # an interpolated string, lexed raw and desugared by the parser.
            j2 = i + 1
            has_interp = False
            while j2 < n and src[j2] != '"':
                if src[j2] == '\\' and j2 + 1 < n:
                    j2 += 2
                    continue
                if src[j2] == '{':
                    has_interp = True
                    break
                j2 += 1
            if not has_interp:
                i += 1
                col += 1
                buf = []
                while i < n and src[i] != '"':
                    if src[i] == '\n':
                        raise PoetError('unterminated string literal', file, start_line, start_col, 'lex')
                    if src[i] == '\\' and i + 1 < n:
                        nxt = src[i + 1]
                        if nxt not in ESCAPES:
                            raise PoetError(f'invalid escape \\{nxt}', file, line, col, 'lex')
                        buf.append(ESCAPES[nxt])
                        i += 2
                        col += 2
                        continue
                    buf.append(src[i])
                    i += 1
                    col += 1
                if i >= n:
                    raise PoetError('unterminated string literal', file, start_line, start_col, 'lex')
                i += 1
                col += 1
                tokens.append(Token('STRING', ''.join(buf), start_line, start_col))
                continue
            # interpolated: capture the raw inner text (escapes left as
            # written) while tracking the single {..} interpolation hole.
            i += 1
            col += 1
            raw = []
            depth = 0
            while i < n and (src[i] != '"' or depth > 0):
                if src[i] == '\n':
                    if depth > 0:
                        raise PoetError('unterminated interpolation in string literal', file, start_line, start_col, 'lex')
                    raise PoetError('unterminated string literal', file, start_line, start_col, 'lex')
                ch = src[i]
                if ch == '\\' and i + 1 < n:
                    raw.append(ch)
                    raw.append(src[i + 1])
                    i += 2
                    col += 2
                    continue
                if ch == '{':
                    if depth > 0:
                        raise PoetError('nested { in string interpolation', file, line, col, 'lex')
                    depth = 1
                    raw.append(ch)
                    i += 1
                    col += 1
                    continue
                if ch == '}' and depth > 0:
                    depth = 0
                    raw.append(ch)
                    i += 1
                    col += 1
                    continue
                if ch == '"' and depth > 0:
                    raise PoetError('nested string literal in string interpolation', file, line, col, 'lex')
                raw.append(ch)
                i += 1
                col += 1
            if depth > 0:
                raise PoetError('unterminated interpolation in string literal', file, start_line, start_col, 'lex')
            if i >= n:
                raise PoetError('unterminated string literal', file, start_line, start_col, 'lex')
            i += 1
            col += 1
            tokens.append(Token('ISTRING', ''.join(raw), start_line, start_col))
            continue
        if c.isalpha() or c == '_':
            m = re.match(r'[A-Za-z_][A-Za-z0-9_]*', src[i:])
            text = m.group(0)
            i += len(text)
            col += len(text)
            tokens.append(Token(KEYWORDS.get(text, 'IDENT'), text, start_line, start_col))
            continue
        two = src[i:i + 2]
        if two == '::':
            tokens.append(Token('COLONCOLON', '::', start_line, start_col)); i += 2; col += 2; continue
        if two == '!=':
            tokens.append(Token('NE', '!=', start_line, start_col)); i += 2; col += 2; continue
        if two == '==':
            tokens.append(Token('EQ', '==', start_line, start_col)); i += 2; col += 2; continue
        if two == '<=':
            tokens.append(Token('LTE', '<=', start_line, start_col)); i += 2; col += 2; continue
        if two == '>=':
            tokens.append(Token('GTE', '>=', start_line, start_col)); i += 2; col += 2; continue
        if two == '&&':
            tokens.append(Token('ANDAND', '&&', start_line, start_col)); i += 2; col += 2; continue
        if two == '||':
            tokens.append(Token('OROR', '||', start_line, start_col)); i += 2; col += 2; continue
        single = {'!': 'BANG', '+': 'PLUS', '-': 'MINUS', '*': 'STAR', '/': 'SLASH',
                  '%': 'PERCENT', '(': 'LPAREN', ')': 'RPAREN', ',': 'COMMA',
                  ';': 'SEMI', '>': 'GT', '<': 'LT', ':': 'COLON',
                  '[': 'LBRACKET', ']': 'RBRACKET', '.': 'DOT',
                  '{': 'LBRACE', '}': 'RBRACE'}
        if c in single:
            tokens.append(Token(single[c], c, start_line, start_col))
            i += 1
            col += 1
            continue
        raise PoetError(f'unexpected character {c!r}', file, line, col, 'lex')

    tokens.append(Token('EOF', '', line, col))
    return tokens


# ---------------------------------------------------------------------------
# AST
# ---------------------------------------------------------------------------

@dataclass
class Node:
    line: int = 0
    col: int = 0


@dataclass
class IntLit(Node):
    value: int = 0


@dataclass
class FloatLit(Node):
    value: float = 0.0


@dataclass
class StrLit(Node):
    value: str = ''


@dataclass
class InterpStr(Node):
    """\"...{expr}...\" desugars to a concat tree of literal and expr parts."""
    parts: list = field(default_factory=list)  # ('lit', str) | ('expr', Node)

@dataclass
class BoolLit(Node):
    value: bool = False


@dataclass
class Name(Node):
    name: str = ''


@dataclass
class ListLit(Node):
    items: list = field(default_factory=list)


@dataclass
class Call(Node):
    func: str = ''
    args: list = field(default_factory=list)
    func_expr: object = None   # set when the callee is not a plain function name


@dataclass
class Index(Node):
    base: object = None
    index: object = None


@dataclass
class Member(Node):
    obj: object = None
    field: str = ''


@dataclass
class StructDecl(Node):
    name: str = ''
    fields: list = field(default_factory=list)


@dataclass
class StructInit(Node):
    sname: str = ''
    values: list = field(default_factory=list)


@dataclass
class ExternDecl(Node):
    """extern name: Ret(Types...); - a host-provided C function."""
    name: str = ''
    ret: str = 'Int'
    param_types: list = field(default_factory=list)
    body: list = field(default_factory=list)   # empty: generic walkers no-op


@dataclass
class BreakStmt(Node):
    pass


@dataclass
class ContinueStmt(Node):
    pass


@dataclass
class SwitchStmt(Node):
    subject: object = None
    cases: list = field(default_factory=list)   # [(value, body), ...]
    default: list = field(default_factory=list)


@dataclass
class Unary(Node):
    op: str = ''
    operand: object = None


@dataclass
class Binary(Node):
    op: str = ''
    left: object = None
    right: object = None


@dataclass
class Ternary(Node):
    cond: object = None
    then: object = None
    else_: object = None


@dataclass
class SpawnExpr(Node):
    fn: str = ''
    args: list = field(default_factory=list)


class VarDecl(Node):
    name: str = ''
    static: bool = False
    value: object = None


@dataclass
class ConstDecl(Node):
    name: str = ''
    value: object = None


@dataclass
class Param(Node):
    name: str = ''
    const: bool = False
    ty_name: str = None


@dataclass
class FuncDecl(Node):
    name: str = ''
    pure: bool = False
    params: list = field(default_factory=list)
    body: list = field(default_factory=list)


@dataclass
class ImportStmt(Node):
    path: str = ''
    alias: str = ''


@dataclass
class IfStmt(Node):
    cond: object = None
    then_block: list = field(default_factory=list)
    else_block: list = field(default_factory=list)


@dataclass
class ForStmt(Node):
    var: str = ''
    iterable: object = None
    body: list = field(default_factory=list)


@dataclass
class WhileStmt(Node):
    cond: object = None
    body: list = field(default_factory=list)


@dataclass
class ReturnStmt(Node):
    value: object = None


@dataclass
class ExprStmt(Node):
    expr: object = None


MISSING = object()


# ---------------------------------------------------------------------------
# parser (LL(1) recursive descent)
# ---------------------------------------------------------------------------

def describe(tok):
    if tok.kind == 'EOF':
        return 'end of file'
    if tok.kind == 'IDENT':
        return f'identifier {tok.text!r}'
    if tok.kind == 'STRING':
        return f'string literal'
    if tok.kind in ('INT', 'FLOAT'):
        return f'number {tok.text!r}'
    return repr(tok.text)


class Parser:
    def __init__(self, tokens, file):
        self.tokens = tokens
        self.i = 0
        self.file = file

    def peek(self, ahead=0):
        return self.tokens[min(self.i + ahead, len(self.tokens) - 1)]

    def next(self):
        tok = self.tokens[self.i]
        self.i += 1
        return tok

    def expect(self, kind, what=None):
        tok = self.peek()
        if tok.kind != kind:
            raise PoetError(f'expected {what or kind}, got {describe(tok)}', self.file, tok.line, tok.col, 'parse')
        return self.next()

    def check(self, kind):
        return self.peek().kind == kind

    def probe_parens(self):
        """From the current '(' scan to its match. Returns (depth1_comma, close_idx)."""
        save = self.i
        depth = 0
        has_comma = False
        j = self.i
        while j < len(self.tokens):
            t = self.tokens[j]
            if t.kind == 'LPAREN':
                depth += 1
            elif t.kind == 'RPAREN':
                depth -= 1
                if depth == 0:
                    self.i = save
                    return has_comma, j
            elif t.kind == 'COMMA' and depth == 1:
                has_comma = True
            j += 1
        self.i = save
        raise PoetError('unclosed parenthesis', self.file, self.peek().line, self.peek().col, 'parse')

    def parse_struct_decl(self):
        kw = self.expect('KW_STRUCT')
        name_tok = self.expect('IDENT', 'a struct name')
        self.expect('COLON')
        self.expect('LBRACE')
        fields = []
        while not self.check('RBRACE'):
            ft = self.expect('IDENT', 'a field name')
            fields.append(ft.text)
            if self.check('SEMI'):
                self.next()
            elif self.check('COMMA'):
                self.next()
        self.expect('RBRACE')
        self.expect('SEMI')
        node = StructDecl(kw.line, kw.col)
        node.name = name_tok.text
        node.fields = fields
        return node

    def is_function_head(self):
        """At IDENT: decide whether this starts a function declaration.
        Form: IDENT ':' (param (',' param)*)? '>'"""
        if self.peek(1).kind != 'COLON':
            return False
        after = self.peek(2)
        if after.kind == 'GT':
            return True
        if after.kind == 'IDENT' and self.peek(3).kind in ('GT', 'COMMA'):
            return True
        # annotated parameter: f: x: Int > ...
        if after.kind == 'IDENT' and self.peek(3).kind == 'COLON' and \
                self.peek(4).kind == 'IDENT' and self.peek(5).kind in ('GT', 'COMMA'):
            return True
        if after.kind == 'KW_CONST' and self.peek(3).kind == 'IDENT' and \
                (self.peek(4).kind in ('GT', 'COMMA') or
                 (self.peek(4).kind == 'COLON' and self.peek(5).kind == 'IDENT' and
                  self.peek(6).kind in ('GT', 'COMMA'))):
            return True
        return False

    def parse(self):
        program = []
        while not self.check('EOF'):
            program.append(self.parse_top_level())
        return program

    def parse_top_level(self):
        tok = self.peek()
        if tok.kind == 'KW_EXTERN':
            return self.parse_extern_decl()
        if tok.kind == 'KW_PUB':
            self.next()
            node = self.parse_top_level()
            node.pub = True
            return node
        if tok.kind == 'KW_USE':
            return self.parse_import()
        if tok.kind == 'KW_CONST':
            return self.parse_const_decl()
        if tok.kind == 'KW_PURE':
            return self.parse_function_decl(pure=True)
        if tok.kind == 'KW_STRUCT':
            return self.parse_struct_decl()
        if tok.kind == 'IDENT':
            if self.is_function_head():
                return self.parse_function_decl(pure=False)
            return self.parse_statement()
        return self.parse_statement()

    def parse_statement_in_function(self):
        # a statement inside a body: only func/param forms with KW_CONST matter
        return self.parse_statement()

    def parse_import(self):
        kw = self.expect('KW_USE')
        path_tok = self.expect('STRING', 'a quoted path')
        alias = ''
        if self.check('IDENT') and self.peek().text == 'as':
            self.next()
            at = self.expect('IDENT', 'a namespace name')
            alias = at.text
        self.expect('SEMI')
        node = ImportStmt(kw.line, kw.col)
        node.path = path_tok.text
        node.alias = alias
        return node

    def parse_extern_decl(self):
        """extern name: Ret(Type, ...); - declare a host-provided C symbol.
        The generated C calls poet_ext_<name>(...); the host links it."""
        kw = self.expect('KW_EXTERN')
        name_tok = self.expect('IDENT', 'a function name')
        self.expect('COLON')
        ret_tok = self.expect('IDENT', 'a return type')
        self.expect('LPAREN')
        params = []
        if not self.check('RPAREN'):
            params.append(self.expect('IDENT', 'a parameter type').text)
            while self.check('COMMA'):
                self.next()
                params.append(self.expect('IDENT', 'a parameter type').text)
        self.expect('RPAREN')
        self.expect('SEMI')
        node = ExternDecl(kw.line, kw.col)
        node.name = name_tok.text
        node.ret = ret_tok.text
        node.param_types = params
        return node

    def parse_const_decl(self):
        kw = self.expect('KW_CONST')
        name_tok = self.expect('IDENT', 'a name')
        self.expect('COLON')
        value = self.parse_expression()
        self.expect('SEMI')
        node = ConstDecl(kw.line, kw.col)
        node.name = name_tok.text
        node.value = value
        return node

    def parse_var_decl(self):
        name_tok = self.expect('IDENT', 'a name')
        static = False
        if self.check('BANG'):
            self.next()
            static = True
        if self.check('SEMI'):
            self.next()
            node = VarDecl(name_tok.line, name_tok.col)
            node.name = name_tok.text
            node.static = static
            node.value = None
            return node
        self.expect('COLON')
        if self.check('KW_STRUCT'):
            # inline struct type definition: p: struct { x, y };
            kw = self.next()
            self.expect('LBRACE')
            fields = []
            while not self.check('RBRACE'):
                ft = self.expect('IDENT', 'a field name')
                fields.append(ft.text)
                if self.check('SEMI'):
                    self.next()
                elif self.check('COMMA'):
                    self.next()
            self.expect('RBRACE')
            self.expect('SEMI')
            node = StructDecl(kw.line, kw.col)
            node.name = name_tok.text
            node.fields = fields
            return node
        value = self.parse_expression()
        self.expect('SEMI')
        node = VarDecl(name_tok.line, name_tok.col)
        node.name = name_tok.text
        node.static = static
        node.value = value
        return node

    def parse_function_decl(self, pure=False):
        if pure:
            self.next()
        name_tok = self.expect('IDENT', 'a function name')
        self.expect('COLON')
        params = []
        if not self.check('GT'):
            params.append(self.parse_param())
            while self.check('COMMA'):
                self.next()
                params.append(self.parse_param())
        self.expect('GT')
        body = self.parse_block(is_function_body=True)
        node = FuncDecl(name_tok.line, name_tok.col)
        node.name = name_tok.text
        node.pure = pure
        node.params = params
        node.body = body
        return node

    def parse_param(self):
        const = False
        if self.check('KW_CONST'):
            self.next()
            const = True
        tok = self.expect('IDENT', 'a parameter name')
        p = Param(tok.line, tok.col)
        p.name = tok.text
        p.const = const
        p.ty_name = None
        if self.check('COLON'):
            self.next()
            tt = self.expect('IDENT', 'a parameter type')
            p.ty_name = tt.text
        return p

    def parse_block(self, is_function_body=False):
        """Parse statements until '>;'. In a function body, a top-level
        '> expr ;' return also closes the body."""
        statements = []
        while True:
            tok = self.peek()
            if tok.kind in ('KW_ELIF', 'KW_ELSE'):
                return statements  # belongs to the enclosing if-chain
            if tok.kind == 'GT':
                nxt = self.peek(1)
                if nxt.kind == 'SEMI':
                    self.next()
                    self.next()
                    return statements
                if nxt.kind in ('KW_ELIF', 'KW_ELSE'):
                    self.next()  # '>' closes the body; elif/else follows
                    return statements
                if is_function_body:
                    ret = self.parse_return_stmt()
                    statements.append(ret)
                    return statements
                statements.append(self.parse_return_stmt())
                continue
            if tok.kind == 'EOF':
                raise PoetError("expected '>;' to close the block", self.file, tok.line, tok.col, 'parse')
            statements.append(self.parse_statement())

    def parse_statement(self):
        tok = self.peek()
        if tok.kind == 'KW_USE':
            return self.parse_import()
        if tok.kind == 'KW_CONST':
            return self.parse_const_decl()
        if tok.kind == 'KW_PURE':
            return self.parse_function_decl(pure=True)
        if tok.kind == 'KW_STRUCT':
            return self.parse_struct_decl()
        if tok.kind == 'KW_SPAWN':
            self.next()
            fn_tok = self.expect('IDENT', 'a function name')
            self.expect('LPAREN')
            args = []
            if not self.check('RPAREN'):
                args.append(self.parse_expression())
                while self.check('COMMA'):
                    self.next()
                    args.append(self.parse_expression())
            self.expect('RPAREN')
            return SpawnExpr(tok.line, tok.col, fn=fn_tok.text, args=args)
        if tok.kind == 'KW_IF':
            return self.parse_if_or_ternary()
        if tok.kind == 'KW_FOR':
            return self.parse_for_stmt()
        if tok.kind == 'KW_WHILE':
            return self.parse_while_stmt()
        if tok.kind == 'KW_BREAK':
            self.next()
            self.expect('SEMI')
            return BreakStmt(tok.line, tok.col)
        if tok.kind == 'KW_CONTINUE':
            self.next()
            self.expect('SEMI')
            return ContinueStmt(tok.line, tok.col)
        if tok.kind == 'KW_SWITCH':
            return self.parse_switch_stmt()
        if tok.kind == 'GT':
            return self.parse_return_stmt()
        if tok.kind == 'IDENT':
            nxt = self.peek(1)
            if nxt.kind in ('COLON', 'BANG') or (nxt.kind == 'SEMI'):
                if self.is_function_head():
                    return self.parse_function_decl(pure=False)
                return self.parse_var_decl()
        return self.parse_expr_stmt()

    def parse_if_or_ternary(self):
        self.expect('KW_IF')
        has_comma, _ = self.probe_parens()  # probe while LPAREN is current
        if has_comma:
            self.next()  # consume LPAREN
            self.i -= 2  # back to 'if' (we consumed KW_IF and LPAREN)
            node = self.parse_ternary()
            self.expect('SEMI')
            st = ExprStmt(node.line, node.col)
            st.expr = node
            return st
        cond = self.parse_parenthesized_expr()
        self.expect('GT')
        then_block = self.parse_block()
        # elif chain: desugars to nested IfStmt in else_block
        if self.check('KW_ELIF'):
            nested = self.parse_elif_tail(nested_line=cond.line)
            node = IfStmt(cond.line, cond.col)
            node.cond = cond
            node.then_block = then_block
            node.else_block = [nested]
            return node
        else_block = []
        if self.check('KW_ELSE'):
            self.next()
            self.expect('GT')
            else_block = self.parse_block()
        node = IfStmt(cond.line, cond.col)
        node.cond = cond
        node.then_block = then_block
        node.else_block = else_block
        return node

    def parse_elif_tail(self, nested_line=0):
        """Parse 'elif (c) > ... >;' (KW_ELIF current); chain further elifs."""
        self.expect('KW_ELIF')
        has_comma, _ = self.probe_parens()
        if has_comma:
            self.next()
            self.i -= 2
            node = self.parse_ternary()
            self.expect('SEMI')
            st = ExprStmt(node.line, node.col)
            st.expr = node
            return st
        cond = self.parse_parenthesized_expr()
        self.expect('GT')
        then_block = self.parse_block()
        node = IfStmt(cond.line, cond.col)
        node.cond = cond
        node.then_block = then_block
        node.else_block = []
        if self.check('KW_ELIF'):
            nested = self.parse_elif_tail(nested_line=cond.line)
            node.else_block = [nested]
        elif self.check('KW_ELSE'):
            self.next()
            self.expect('GT')
            node.else_block = self.parse_block()
        return node

    def parse_switch_stmt(self):
        kw = self.expect('KW_SWITCH')
        subject = self.parse_parenthesized_expr()
        self.expect('LBRACE')
        cases = []
        default = []
        while not self.check('RBRACE'):
            self.expect('KW_CASE')
            value = self.parse_expression()
            self.expect('COLON')
            self.expect('GT')
            body = self.parse_block()
            cases.append((value, body))
        self.expect('RBRACE')
        self.expect('SEMI')
        node = SwitchStmt(kw.line, kw.col)
        node.subject = subject
        node.cases = cases
        node.default = default
        return node

    def parse_parenthesized_expr(self):
        self.expect('LPAREN')
        expr = self.parse_expression()
        self.expect('RPAREN')
        return expr

    def parse_ternary(self):
        self.expect('KW_IF')
        self.expect('LPAREN')
        cond = self.parse_expression()
        self.expect('COMMA')
        then = self.parse_expression()
        self.expect('COLON')
        else_ = self.parse_expression()
        self.expect('RPAREN')
        node = Ternary(cond.line, cond.col)
        node.cond = cond
        node.then = then
        node.else_ = else_
        return node

    def parse_for_stmt(self):
        kw = self.expect('KW_FOR')
        if self.check('COLON'):
            self.next()
        var_tok = self.expect('IDENT', 'a loop variable')
        self.expect('KW_IN', "'in'")
        iterable = self.parse_assignment(stop_gt=True)
        self.expect('GT')
        body = self.parse_block()
        node = ForStmt(kw.line, kw.col)
        node.var = var_tok.text
        node.iterable = iterable
        node.body = body
        return node

    def parse_while_stmt(self):
        kw = self.expect('KW_WHILE')
        if self.check('COLON'):
            self.next()
        cond = self.parse_parenthesized_expr()
        self.expect('GT')
        body = self.parse_block()
        node = WhileStmt(kw.line, kw.col)
        node.cond = cond
        node.body = body
        return node

    def parse_return_stmt(self):
        gt = self.expect('GT')
        value = self.parse_expression()
        if self.check('SEMI'):
            self.next()
        elif self.check('GT') and self.peek(1).kind == 'SEMI':
            pass  # '> value >;' - the block parser closes the block
        else:
            tok = self.peek()
            raise PoetError(f"expected ';' after return value, got {describe(tok)}",
                            self.file, tok.line, tok.col, 'parse')
        node = ReturnStmt(gt.line, gt.col)
        node.value = value
        return node

    def parse_expr_stmt(self):
        expr = self.parse_expression(stop_gt=True)
        if self.check('SEMI'):
            self.next()
        elif self.check('GT') and self.peek(1).kind == 'SEMI':
            pass  # 'expr >;' - implicit return inside a function body
        else:
            tok = self.peek()
            raise PoetError(f"expected ';' after expression, got {describe(tok)}",
                            self.file, tok.line, tok.col, 'parse')
        node = ExprStmt(expr.line, expr.col)
        node.expr = expr
        return node

    def parse_expression(self, stop_gt=False):
        return self.parse_assignment(stop_gt=stop_gt)

    def parse_logical_or(self, stop_gt=False):
        left = self.parse_logical_and(stop_gt=stop_gt)
        while self.check('OROR'):
            tok = self.next()
            node = Binary(tok.line, tok.col)
            node.op = '||'
            node.left = left
            node.right = self.parse_logical_and(stop_gt=stop_gt)
            left = node
        return left

    def parse_logical_and(self, stop_gt=False):
        left = self.parse_comparison(stop_gt=stop_gt)
        while self.check('ANDAND'):
            tok = self.next()
            node = Binary(tok.line, tok.col)
            node.op = '&&'
            node.left = left
            node.right = self.parse_comparison(stop_gt=stop_gt)
            left = node
        return left

    def parse_assignment(self, stop_gt=False):
        left = self.parse_logical_or(stop_gt=stop_gt)
        if self.check('COLONCOLON'):
            self.next()
            right = self.parse_assignment()
            node = Binary(left.line, left.col)
            node.op = '::'
            node.left = left
            node.right = right
            return node
        return left

    def parse_comparison(self, stop_gt=False):
        left = self.parse_additive()
        while self.peek().kind in ('EQ', 'NE', 'LT', 'LTE', 'GT', 'GTE'):
            if stop_gt and self.check('GT'):
                break  # '>' opens the block; it cannot be a comparison here
            op = self.next()
            right = self.parse_additive()
            node = Binary(left.line, left.col)
            node.op = op.text
            node.left = left
            node.right = right
            left = node
        return left

    def parse_additive(self):
        left = self.parse_multiplicative()
        while self.check('PLUS') or self.check('MINUS'):
            op = self.next()
            right = self.parse_multiplicative()
            node = Binary(left.line, left.col)
            node.op = op.text
            node.left = left
            node.right = right
            left = node
        return left

    def parse_multiplicative(self):
        left = self.parse_unary()
        while self.peek().kind in ('STAR', 'SLASH', 'PERCENT'):
            op = self.next()
            right = self.parse_unary()
            node = Binary(left.line, left.col)
            node.op = op.text
            node.left = left
            node.right = right
            left = node
        return left

    def parse_unary(self):
        if self.check('BANG'):
            op = self.next()
            node = Unary(op.line, op.col)
            node.op = '!'
            node.operand = self.parse_unary()
            return node
        if self.check('MINUS'):
            op = self.next()
            node = Unary(op.line, op.col)
            node.op = '-'
            node.operand = self.parse_unary()
            return node
        return self.parse_postfix()

    def parse_postfix(self):
        node = self.parse_primary()
        while True:
            if self.check('LPAREN'):
                if isinstance(node, Member) and isinstance(node.obj, Name):
                    # namespace call: m.fn(x) -> func='m.fn'
                    call_tok = self.next()
                    args = []
                    if not self.check('RPAREN'):
                        args.append(self.parse_expression())
                        while self.check('COMMA'):
                            self.next()
                            args.append(self.parse_expression())
                    self.expect('RPAREN')
                    call = Call(call_tok.line, call_tok.col)
                    call.func = f'{node.obj.name}.{node.field}'
                    call.func_expr = None
                    call.args = args
                    node = call
                    continue
                if not isinstance(node, Name):
                    raise PoetError('only a function name can be called', self.file, self.peek().line, self.peek().col, 'parse')
                call_tok = self.next()
                args = []
                if not self.check('RPAREN'):
                    args.append(self.parse_expression())
                    while self.check('COMMA'):
                        self.next()
                        args.append(self.parse_expression())
                self.expect('RPAREN')
                call = Call(call_tok.line, call_tok.col)
                call.func = node.name
                call.func_expr = node
                call.args = args
                node = call
                continue
            if self.check('LBRACKET'):
                lb = self.next()
                index = self.parse_expression()
                self.expect('RBRACKET')
                node = Index(lb.line, lb.col, base=node, index=index)
                continue
            if self.check('DOT'):
                dot = self.next()
                ft = self.expect('IDENT', 'a field name')
                node = Member(dot.line, dot.col, obj=node, field=ft.text)
                continue
            break
        return node

    def parse_primary(self):
        tok = self.peek()
        if tok.kind == 'INT':
            self.next()
            return IntLit(tok.line, tok.col, value=int(tok.text))
        if tok.kind == 'FLOAT':
            self.next()
            return FloatLit(tok.line, tok.col, value=float(tok.text))
        if tok.kind == 'STRING':
            self.next()
            return StrLit(tok.line, tok.col, value=tok.text)
        if tok.kind == 'ISTRING':
            self.next()
            return self._desugar_interp(tok)
        if tok.kind == 'KW_TRUE':
            self.next()
            return BoolLit(tok.line, tok.col, value=True)
        if tok.kind == 'KW_FALSE':
            self.next()
            return BoolLit(tok.line, tok.col, value=False)
        if tok.kind == 'IDENT':
            self.next()
            if self.check('LBRACE'):
                self.next()
                values = []
                if not self.check('RBRACE'):
                    values.append(self.parse_expression())
                    while self.check('COMMA'):
                        self.next()
                        values.append(self.parse_expression())
                self.expect('RBRACE')
                return StructInit(tok.line, tok.col, sname=tok.text, values=values)
            return Name(tok.line, tok.col, name=tok.text)
        if tok.kind == 'KW_IF':
            return self.parse_ternary()
        if tok.kind == 'KW_SPAWN':
            self.next()
            fn_tok = self.expect('IDENT', 'a function name')
            self.expect('LPAREN')
            args = []
            if not self.check('RPAREN'):
                args.append(self.parse_expression())
                while self.check('COMMA'):
                    self.next()
                    args.append(self.parse_expression())
            self.expect('RPAREN')
            return SpawnExpr(tok.line, tok.col, fn=fn_tok.text, args=args)
        if tok.kind == 'LPAREN':
            if self.peek(1).kind == 'RPAREN':
                self.next()
                self.next()
                node = ListLit(tok.line, tok.col)
                node._list_len = 0
                return node
            has_comma, _ = self.probe_parens()
            self.next()  # consume LPAREN
            if has_comma:
                items = [self.parse_expression()]
                while self.check('COMMA'):
                    self.next()
                    items.append(self.parse_expression())
                self.expect('RPAREN')
                node = ListLit(tok.line, tok.col)
                node.items = items
                node._list_len = len(items)
                return node
            expr = self.parse_expression()
            self.expect('RPAREN')
            return expr
        raise PoetError(f'unexpected {describe(tok)}', self.file, tok.line, tok.col, 'parse')

    def _desugar_interp(self, tok):
        """Split an ISTRING token into literal and {expr} parts, then build a
        right-leaning concat tree: ((lit + expr) + lit) ... All concatenation
        is via '+', which the analyzer already checks must have String on one
        side; the desugar inserts str() around non-string holes."""
        raw = tok.text
        parts = []
        buf = []
        i = 0
        n = len(raw)
        while i < n:
            ch = raw[i]
            if ch == '\\' and i + 1 < n:
                nxt = raw[i + 1]
                if nxt not in ESCAPES:
                    raise PoetError(f'invalid escape \\{nxt}', self.file, tok.line, tok.col, 'lex')
                buf.append(ESCAPES[nxt])
                i += 2
                continue
            if ch == '{':
                if buf:
                    parts.append(('lit', ''.join(buf)))
                    buf = []
                expr_src = raw[i + 1:raw.index('}', i)]
                expr_toks = lex(expr_src, f'<interpolation at {tok.line}:{tok.col}>')
                if not any(t.kind != 'EOF' for t in expr_toks):
                    raise PoetError('empty { } interpolation', self.file, tok.line, tok.col, 'parse')
                sub = Parser(expr_toks, self.file)
                expr = sub.parse_expression()
                rest = [t for t in sub.tokens[sub.i:] if t.kind != 'EOF']
                if rest:
                    raise PoetError('invalid expression in { } interpolation', self.file, tok.line, tok.col, 'parse')
                parts.append(('expr', expr))
                i = raw.index('}', i) + 1
                continue
            buf.append(ch)
            i += 1
        if buf:
            parts.append(('lit', ''.join(buf)))
        if not parts:
            return StrLit(tok.line, tok.col, value='')
        if len(parts) == 1 and parts[0][0] == 'lit':
            return StrLit(tok.line, tok.col, value=parts[0][1])
        node = InterpStr(tok.line, tok.col)
        node.parts = parts
        return node


# ---------------------------------------------------------------------------
# type system
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Ty:
    kind: str
    element: object = None

    def __str__(self):
        if self.kind == 'List':
            return f'List<{self.element}>'
        return self.kind

    def is_numeric(self):
        return self.kind in ('Int', 'Float')
    def is_void(self):
        return self.kind == 'Void'


INT = Ty('Int')
RESULT = Ty('Result')
FLOAT = Ty('Float')
STRING = Ty('String')
BOOL = Ty('Bool')
VOID = Ty('Void')
HANDLE = Ty('Handle')
ANY = Ty('Any')


def numeric_promote(a, b):
    """Int+Int -> Int; anything numeric with Float -> Float; ANY absorbs."""
    if a is ANY or a.kind == 'Any':
        return b if b.is_numeric() or b.kind == 'Any' else None
    if b is ANY or b.kind == 'Any':
        return a if a.is_numeric() else None
    if a == b:
        return a
    if a.is_numeric() and b.is_numeric():
        return FLOAT if (a.kind == 'Float' or b.kind == 'Float') else INT
    return None


def join_types(a, b):
    if a is not None and a.kind == 'Result' and b is not None:
        if b.kind == 'Result' or b.kind == 'Any':
            return a
        return None
    if b is not None and b.kind == 'Result' and a is not None:
        if a.kind == 'Result' or a.kind == 'Any':
            return b
        return None
    if a is not None and a.kind == 'Func' and b is not None and b.kind == 'Func':
        return a if a.element == b.element else Ty('Func', a.element or b.element)
    if b is not None and b.kind == 'Func' and a is not None and a.kind == 'Any':
        return b
    if a is not None and a.kind == 'Func' and b is not None and b.kind == 'Any':
        return a
    if a is None or b is None:
        return None
    if a.kind == 'Any':
        return b
    if b.kind == 'Any':
        return a
    if a.kind == 'Void' or b.kind == 'Void':
        return a if a.kind == b.kind else None
    if a == b:
        return a
    if a.is_numeric() and b.is_numeric():
        return FLOAT if (a.kind == 'Float' or b.kind == 'Float') else INT
    if a.kind == 'List' and b.kind == 'List':
        el = join_types(a.element, b.element)
        if el is None:
            return None
        return Ty('List', el)
    return None


@dataclass
class VarInfo:
    name: str
    ty: object
    node: object
    const: bool = False


class Scope:
    def __init__(self, parent=None):
        self.parent = parent
        self.vars = {}

    def enter_block(self):
        return Scope(self)

    def declare_var(self, name, ty, node, const=False):
        if name in self.vars:
            raise PoetError(f"'{name}' is already declared in this scope", node.line, node.col, 'semantic')
        info = VarInfo(name, ty, node, const=const)
        self.vars[name] = info
        return info

    def lookup_local(self, name):
        return self.vars.get(name)

    def lookup_var(self, name):
        scope = self
        while scope is not None:
            if name in scope.vars:
                return scope.vars[name]
            scope = scope.parent
        return None


# ---------------------------------------------------------------------------
# semantic analysis
# ---------------------------------------------------------------------------

@dataclass
class FuncInfo:
    name: str
    pure: bool
    node: object
    params: list = field(default_factory=list)
    param_types: list = field(default_factory=list)
    return_ty: object = None


C_KEYWORDS = {
    'auto', 'break', 'case', 'char', 'const', 'continue', 'default', 'do',
    'double', 'else', 'enum', 'extern', 'float', 'for', 'goto', 'if',
    'inline', 'int', 'long', 'register', 'restrict', 'return', 'short',
    'signed', 'sizeof', 'static', 'struct', 'switch', 'typedef', 'union',
    'unsigned', 'void', 'volatile', 'while', '_Bool',
}

def c_name(name):
    if name in C_KEYWORDS:
        return 'poet_' + name
    return name

MATH_BUILTINS = {'sqrt', 'exp', 'ln', 'pow', 'abs', 'floor', 'ceil', 'round',
                 'min', 'max'}
BUILTINS_PURE = {'len', 'range', 'str', 'find', 'slice',
                 'ok', 'fail', 'unwrap', 'is_ok', 'err_of'} | MATH_BUILTINS
BUILTINS_MUTATORS = {'push', 'pop', 'insert', 'remove'}
BUILTINS_THREADS = {'spawn', 'join', 'pmap', 'preduce', 'pfilter'}
BUILTINS_ALL = {'log', 'len', 'range', 'str', 'find', 'slice'} | BUILTINS_MUTATORS | BUILTINS_THREADS

# the only types allowed in parameter annotations (f: x: Int >) and in
# extern declarations; they map 1:1 onto the C ABI
SCALAR_TYPES = {'Int': INT, 'Float': FLOAT, 'String': STRING, 'Bool': BOOL}


class Analyzer:
    def __init__(self, file, classpath):
        self.file = file
        self.classpath = list(classpath)
        self.consts = {}          # name -> ConstDecl
        self.top_vars = {}        # name -> VarDecl (top level)
        self.functions = {}       # name -> FuncInfo
        self.structs = {}         # name -> StructDecl (field order list)
        self._priv_names = set()
        self.const_values = {}
        self.top_reassigns = []
        self.current_fn = None
        self.loop_depth = 0
        self._pending_member_inits = []
        self._pending_kernels = []
        self._deferred_kernel_fns = set()
        self._preduce_kernel_fns = set()

    # -- imports --
    def resolve_imports(self, program, visited, import_stack):
        resolved = []
        for node in program:
            if isinstance(node, ImportStmt):
                tree = self.import_module(node.path, visited, import_stack)
                if node.alias:
                    tree = self._namespace(tree, node.alias)
                resolved.extend(tree)
            else:
                resolved.append(node)
        return resolved

    def _namespace(self, tree, alias):
        """Rename pub-declared top-level decls to alias__name and drop
        non-pub decls from the module's public surface (they keep their
        names only if they do not clash; renamed decls point at them)."""
        out = []
        for node in tree:
            if isinstance(node, (FuncDecl, ConstDecl, VarDecl, StructDecl)):
                pub = getattr(node, 'pub', False)
                if pub:
                    node.name = f'{alias}__{node.name}'
                else:
                    # private: prefix to avoid clashes, marked unprefixed-in-body
                    node.name = f'{alias}__{node.name}'
                    node._priv = True
                out.append(node)
            else:
                out.append(node)
        return out

    def import_module(self, path, visited, import_stack):
        root = os.path.dirname(os.path.abspath(self.file))
        # classpath dirs, plus subdirectories of classpath dirs (Java-style package paths)
        search_dirs = [root]
        for d in self.classpath:
            search_dirs.append(d)
            head, tail = os.path.split(path)
            if head:
                # e.g. classpath=lib, path=math/poet.poet -> also try lib/math
                search_dirs.append(os.path.join(d, head))
        for d in search_dirs:
            c = os.path.join(d, path)
            if os.path.isfile(c):
                abs_path = os.path.abspath(c)
                break
        else:
            raise PoetError(f'cannot resolve import {path!r}', self.file, None, None, 'semantic')
        if abs_path in visited:
            return []
        if abs_path in import_stack:
            raise PoetError(f'circular import: {path}', self.file, None, None, 'semantic')
        visited.add(abs_path)
        import_stack.append(abs_path)
        try:
            with open(abs_path, 'rb') as fh:
                src = _read_text(fh)
            tree = Parser(lex(src, abs_path), abs_path).parse()
            return self.resolve_imports(tree, visited, import_stack)
        finally:
            import_stack.pop()

    # -- top level --
    def analyze(self, program):
        self.program = program

        # collect declarations
        for node in program:
            if isinstance(node, ConstDecl):
                if node.name in self.consts or node.name in self.top_vars:
                    raise PoetError(f"'{node.name}' is already declared", node.line, node.col, 'semantic')
                self.consts[node.name] = node
            elif isinstance(node, VarDecl):
                if node.name in self.consts:
                    raise PoetError(f"'{node.name}' is already declared as a const", node.line, node.col, 'semantic')
                if node.name in self.top_vars:
                    # second top-level appearance: an assignment to the same var
                    node._is_assign = True
                    first = self.top_vars[node.name]
                    node._ty = getattr(first, '_ty', ANY)
                    node._list_len = getattr(first, '_list_len', 0)
                    self.top_reassigns.append(node)
                    continue
                self.top_vars[node.name] = node
            elif isinstance(node, FuncDecl):
                if node.name in self.functions:
                    raise PoetError(f"'{node.name}' is already declared", node.line, node.col, 'semantic')
                info = FuncInfo(node.name, node.pure, node,
                                params=list(node.params),
                                param_types=[ANY] * len(node.params))
                info.annotated = [getattr(p, 'ty_name', None) is not None
                                  for p in node.params]
                struct_names = {n.name for n in program
                                if isinstance(n, StructDecl)}
                for i, p in enumerate(node.params):
                    tname = getattr(p, 'ty_name', None)
                    if tname is None:
                        continue
                    at = SCALAR_TYPES.get(tname)
                    if at is None and tname in struct_names:
                        at = Ty('Struct', tname)
                    if at is None:
                        raise PoetError(
                            f"unknown parameter type '{tname}' for '{node.name}' "
                            '(use Int, Float, String, Bool)',
                            node.line, node.col, 'semantic')
                    info.param_types[i] = at
                self.functions[node.name] = info
                if getattr(node, '_priv', False) or '__' in node.name and \
                        not getattr(node, 'pub', False):
                    self._priv_names.add(node.name)
            elif isinstance(node, ExternDecl):
                if node.name in self.functions or node.name in self.top_vars \
                        or node.name in self.consts:
                    raise PoetError(f"'{node.name}' is already declared",
                                    node.line, node.col, 'semantic')
                ret = SCALAR_TYPES.get(node.ret)
                if ret is None:
                    raise PoetError(
                        f"unknown type '{node.ret}' in extern declaration of "
                        f"'{node.name}' (use Int, Float, String, Bool)",
                        node.line, node.col, 'semantic')
                pts = []
                fake = []
                for j, pt_name in enumerate(node.param_types):
                    pt = SCALAR_TYPES.get(pt_name)
                    if pt is None:
                        raise PoetError(
                            f"unknown type '{pt_name}' in extern declaration of "
                            f"'{node.name}' (use Int, Float, String, Bool)",
                            node.line, node.col, 'semantic')
                    pts.append(pt)
                    fp = Param(node.line, node.col)
                    fp.name = f'_{j}'
                    fake.append(fp)
                info = FuncInfo(node.name, False, node, params=fake, param_types=pts)
                info.return_ty = ret
                info.is_extern = True
                info.annotated = [False] * len(fake)
                self.functions[node.name] = info
            elif isinstance(node, StructDecl):
                if node.name in self.structs:
                    raise PoetError(f"struct '{node.name}' is already declared", node.line, node.col, 'semantic')
                if not node.fields:
                    raise PoetError(f"struct '{node.name}' has no fields", node.line, node.col, 'semantic')
                self.structs[node.name] = node

        top_scope = Scope()
        self._top_scope = top_scope

        # declare every top-level var in the scope (order-free declarations)
        for name, node in self.top_vars.items():
            if node.value is not None:
                node._ty = self.type_check_expr(node.value, top_scope)
                if isinstance(node.value, ListLit):
                    node._list_len = len(node.value.items)
                if self._value_has_deferred_member(node.value):
                    self._pending_member_inits.append(node)
                top_scope.declare_var(name, node._ty, node)
            else:
                node._ty = ANY
                node._list_len = 0
                top_scope.declare_var(name, ANY, node)

        # constants: graph, consistency, evaluation (before statements and
        # bodies, so statement checks see const values and list lengths)
        self._analyze_consts()

        # top-level statements. A reassignment (a second 'x: v;' appearance
        # of an existing var) goes through the normal assignment check, so a
        # type-mismatched value is caught now instead of reaching codegen as
        # invalid C (or, for Int/Float, silently truncating).
        for node in program:
            if isinstance(node, VarDecl):
                if getattr(node, '_is_assign', False):
                    self.type_check_statement(node, top_scope)
                continue
            if isinstance(node, (ConstDecl, FuncDecl, ImportStmt)):
                continue
            self.type_check_statement(node, top_scope)

        # push-refined lists: a kernel whose list element was still Any in
        # the initializer pass is re-run now that the statements (and their
        # push refinements) are final, so the kernel parameter pins.
        pending, self._pending_kernels = self._pending_kernels, []
        for knode in pending:
            self._recheck_kernel_site(knode, top_scope)

        # functions: collect call sites, infer param types, check bodies
        self._infer_and_check_functions(top_scope)
        # member reads/writes on push-refined lists inside top-level
        # initializers were deferred; the element types are final now
        self._recheck_deferred_members(top_scope)
        self._check_spawn_isolation()

        # purity
        self._check_purity()

        # void values (needs the final return types)
        self._check_void_values()
        return program

    # -- call-site collection and function checking --
    def _collect_calls(self, expr, env, sites):
        if isinstance(expr, SpawnExpr):
            fn = self.functions.get(expr.fn)
            if fn is not None:
                sites.setdefault(expr.fn, []).append(
                    [self.type_check_expr(a, env) for a in expr.args])
            for a in expr.args:
                self._collect_calls(a, env, sites)
            return
        if isinstance(expr, Call):
            if expr.func not in BUILTINS_ALL:
                if expr.func in self.functions:
                    sites.setdefault(expr.func, []).append(
                        [self.type_check_expr(a, env) for a in expr.args])
            for a in expr.args:
                self._collect_calls(a, env, sites)
            return
        if isinstance(expr, Binary):
            self._collect_calls(expr.left, env, sites)
            self._collect_calls(expr.right, env, sites)
            return
        if isinstance(expr, Unary):
            self._collect_calls(expr.operand, env, sites)
            return
        if isinstance(expr, Ternary):
            self._collect_calls(expr.cond, env, sites)
            self._collect_calls(expr.then, env, sites)
            self._collect_calls(expr.else_, env, sites)
            return
        if isinstance(expr, InterpStr):
            for kind, part in expr.parts:
                if kind == 'expr':
                    self._collect_calls(part, env, sites)
            return
        if isinstance(expr, ListLit):
            for it in expr.items:
                self._collect_calls(it, env, sites)

    def _collect_calls_stmt(self, stmt, env, sites):
        if isinstance(stmt, VarDecl):
            if stmt.value is not None:
                self._collect_calls(stmt.value, env, sites)
        elif isinstance(stmt, ConstDecl):
            self._collect_calls(stmt.value, env, sites)
        elif isinstance(stmt, ExprStmt):
            self._collect_calls(stmt.expr, env, sites)
        elif isinstance(stmt, ReturnStmt):
            self._collect_calls(stmt.value, env, sites)
        elif isinstance(stmt, IfStmt):
            self._collect_calls(stmt.cond, env, sites)
            for st in stmt.then_block:
                self._collect_calls_stmt(st, env, sites)
            for st in stmt.else_block:
                self._collect_calls_stmt(st, env, sites)
        elif isinstance(stmt, ForStmt):
            self._collect_calls(stmt.iterable, env, sites)
            inner = env.enter_block()
            inner.declare_var(stmt.var, INT, stmt)
            for st in stmt.body:
                self._collect_calls_stmt(st, inner, sites)
        elif isinstance(stmt, WhileStmt):
            self._collect_calls(stmt.cond, env, sites)
            for st in stmt.body:
                self._collect_calls_stmt(st, env, sites)

    def _check_thread_kernels(self):
        """After return types are inferred, reject pmap/preduce uses whose
        function results the current C kernels cannot produce."""

        def check_expr(e):
            if isinstance(e, Call) and e.func == 'pfilter':
                fn = self.functions.get(e.args[0].name) \
                    if isinstance(e.args[0], Name) else None
                if fn is not None and fn.return_ty is not None \
                        and fn.return_ty.kind not in ('Bool', 'Any'):
                    raise PoetError(
                        f"pfilter() predicate '{fn.name}' must return Bool "
                        f'(got {fn.return_ty})',
                        e.line, e.col, 'semantic')
                for a in e.args:
                    check_expr(a)
            elif isinstance(e, Call) and e.func == 'pmap':
                fn = self.functions.get(e.args[0].name) \
                    if isinstance(e.args[0], Name) else None
                if fn is not None and fn.return_ty is not None \
                        and fn.return_ty.kind not in ('Int', 'Float',
                                                      'String', 'Struct',
                                                      'Any'):
                    raise PoetError(
                        f'pmap() over a list of suffix {fn.return_ty} '
                        f'returning {fn.return_ty} is not supported yet '
                        '(Int, Float, String and struct lists of matching '
                        'pure functions)',
                        e.line, e.col, 'semantic')
                for a in e.args:
                    check_expr(a)
            elif isinstance(e, Binary):
                check_expr(e.left); check_expr(e.right)
            elif isinstance(e, Unary):
                check_expr(e.operand)
            elif isinstance(e, Ternary):
                check_expr(e.cond); check_expr(e.then); check_expr(e.else_)
            elif isinstance(e, ListLit):
                for it in e.items:
                    check_expr(it)
            elif isinstance(e, Index):
                check_expr(e.base); check_expr(e.index)
            elif isinstance(e, InterpStr):
                for kind, p in e.parts:
                    if kind == 'expr':
                        check_expr(p)

        def check_stmt(s):
            if isinstance(s, VarDecl) and s.value is not None:
                check_expr(s.value)
            elif isinstance(s, ConstDecl):
                check_expr(s.value)
            elif isinstance(s, ExprStmt):
                check_expr(s.expr)
            elif isinstance(s, ReturnStmt) and s.value is not None:
                check_expr(s.value)
            elif isinstance(s, IfStmt):
                check_expr(s.cond)
                for st in s.then_block:
                    check_stmt(st)
                for st in s.else_block:
                    check_stmt(st)
            elif isinstance(s, ForStmt):
                check_expr(s.iterable)
                for st in s.body:
                    check_stmt(st)
            elif isinstance(s, WhileStmt):
                check_expr(s.cond)
                for st in s.body:
                    check_stmt(st)

        for node in self.program:
            check_stmt(node)

    def _check_spawn_isolation(self):
        """A spawned task may not read or write globals: it runs on another
        thread while the parent mutates them. Deep-copied arguments and its
        own locals are the only state it may touch."""
        found = []
        for node in self.program:
            if isinstance(node, (VarDecl, ConstDecl)) and node.value is not None:
                self._spawn_walk_expr(node.value, found)
            elif isinstance(node, ExprStmt):
                self._spawn_walk_expr(node.expr, found)
            if found:
                raise PoetError(
                    f"spawned task '{found[0]}' reads or writes a global; "
                    'tasks receive only deep-copied arguments and cannot '
                    'touch shared state',
                    node.line, node.col, 'semantic')

    def _spawn_walk_stmt(self, st, found):
        if isinstance(st, ExprStmt):
            self._spawn_walk_expr(st.expr, found)
        elif isinstance(st, VarDecl) and st.value is not None:
            self._spawn_walk_expr(st.value, found)
        elif isinstance(st, IfStmt):
            self._spawn_walk_expr(st.cond, found)
            for s in st.then_block:
                self._spawn_walk_stmt(s, found)
            for s in st.else_block:
                self._spawn_walk_stmt(s, found)
        elif isinstance(st, ForStmt):
            self._spawn_walk_expr(st.iterable, found)
            for s in st.body:
                self._spawn_walk_stmt(s, found)
        elif isinstance(st, WhileStmt):
            self._spawn_walk_expr(st.cond, found)
            for s in st.body:
                self._spawn_walk_stmt(s, found)
        elif isinstance(st, ReturnStmt):
            if st.value is not None:
                self._spawn_walk_expr(st.value, found)

    def _spawn_walk_expr(self, e, found):
        if isinstance(e, SpawnExpr):
            fn = self.functions.get(e.fn)
            if fn is not None:
                for st in fn.node.body:
                    self._collect_global_uses(st, fn, found)
            for a in e.args:
                self._spawn_walk_expr(a, found)
            return
        if isinstance(e, Call) and e.func == 'spawn':
            fn_name = e.args[0].name if isinstance(e.args[0], Name) else None
            fn = self.functions.get(fn_name) if fn_name else None
            if fn is not None:
                for st in fn.node.body:
                    self._collect_global_uses(st, fn, found)
            for a in e.args[1:]:
                self._spawn_walk_expr(a, found)
            return
        for child in self._child_exprs(e):
            self._spawn_walk_expr(child, found)

    def _child_exprs(self, e):
        if isinstance(e, Binary):
            return [e.left, e.right]
        if isinstance(e, Unary):
            return [e.operand]
        if isinstance(e, Ternary):
            return [e.cond, e.then, e.else_]
        if isinstance(e, Call):
            return list(e.args)
        if isinstance(e, ListLit):
            return list(e.items)
        if isinstance(e, Index):
            return [e.base, e.index]
        if isinstance(e, Member):
            return [e.obj]
        if isinstance(e, Unary) or isinstance(e, StructInit):
            return list(e.values) if isinstance(e, StructInit) else [e.operand]
        if isinstance(e, InterpStr):
            return [p for kind, p in e.parts if kind == 'expr']
        if isinstance(e, SpawnExpr):
            return list(e.args)
        return []

    def _stmt_children(self, node):
        if isinstance(node, VarDecl):
            return []
        return []

    def _collect_global_uses(self, st, fn, found):
        """Record spawned function names whose bodies use top-level vars."""
        if isinstance(st, ExprStmt):
            self._gu_expr(st.expr, fn, found)
        elif isinstance(st, VarDecl):
            if st.value is not None:
                self._gu_expr(st.value, fn, found)
        elif isinstance(st, ReturnStmt):
            if st.value is not None:
                self._gu_expr(st.value, fn, found)
        elif isinstance(st, IfStmt):
            self._gu_expr(st.cond, fn, found)
            for s in st.then_block:
                self._collect_global_uses(s, fn, found)
            for s in st.else_block:
                self._collect_global_uses(s, fn, found)
        elif isinstance(st, ForStmt):
            self._gu_expr(st.iterable, fn, found)
            for s in st.body:
                self._collect_global_uses(s, fn, found)
        elif isinstance(st, WhileStmt):
            self._gu_expr(st.cond, fn, found)
            for s in st.body:
                self._collect_global_uses(s, fn, found)

    def _gu_expr(self, e, fn, found):
        if isinstance(e, Name):
            if e.name in self.top_vars and \
                    not any(p.name == e.name for p in fn.params):
                if fn.name not in found:
                    found.append(fn.name)
            return
        for child in self._child_exprs(e):
            self._gu_expr(child, fn, found)

    def _infer_and_check_functions(self, top_scope):
        sites = {}
        for node in self.program:
            if isinstance(node, FuncDecl):
                continue
            self._collect_calls_stmt(node, top_scope, sites)
        for fn in self.functions.values():
            if getattr(fn, 'is_extern', False):
                continue
            body_scope = Scope(top_scope)
            for p in fn.params:
                body_scope.declare_var(p.name, ANY, p, const=p.const)
            for st in fn.node.body:
                self._collect_calls_stmt(st, body_scope, sites)

        # list usage: a param that is indexed or for-in'd in the body is a list
        def body_calls_param(fn, param_name):
            """True when the body CALLS this param as a function."""
            found = []

            def walk(node):
                if isinstance(node, Call) and isinstance(getattr(node, 'func_expr', None), Name) \
                        and node.func_expr.name == param_name:
                    found.append(True)
                    return
                if isinstance(node, Binary):
                    walk(node.left); walk(node.right)
                elif isinstance(node, Unary):
                    walk(node.operand)
                elif isinstance(node, Ternary):
                    walk(node.cond); walk(node.then); walk(node.else_)
                elif isinstance(node, InterpStr):
                    for kind, part in node.parts:
                        if kind == 'expr':
                            walk(part)
                elif isinstance(node, ListLit):
                    for it in node.items:
                        walk(it)
                elif isinstance(node, Call):
                    for a in node.args:
                        walk(a)
                elif isinstance(node, ExprStmt):
                    walk(node.expr)
                elif isinstance(node, ReturnStmt):
                    walk(node.value)
                elif isinstance(node, VarDecl):
                    if node.value is not None:
                        walk(node.value)
                elif isinstance(node, IfStmt):
                    walk(node.cond)
                    for st in node.then_block:
                        walk(st)
                    for st in node.else_block:
                        walk(st)
                elif isinstance(node, ForStmt):
                    walk(node.iterable)
                    for st in node.body:
                        walk(st)
                elif isinstance(node, WhileStmt):
                    walk(node.cond)
                    for st in node.body:
                        walk(st)

            for st in fn.node.body:
                walk(st)
            return bool(found)

        def body_uses_list(fn, param_name):
            found = []

            def walk(node):
                if isinstance(node, Index) and isinstance(node.base, Name) and \
                        node.base.name == param_name:
                    found.append(True)
                    return
                if isinstance(node, ForStmt) and isinstance(node.iterable, Name) and \
                        node.iterable.name == param_name:
                    found.append(True)
                    return
                if isinstance(node, Binary):
                    walk(node.left); walk(node.right)
                elif isinstance(node, Unary):
                    walk(node.operand)
                elif isinstance(node, Ternary):
                    walk(node.cond); walk(node.then); walk(node.else_)
                elif isinstance(node, ListLit):
                    for it in node.items:
                        walk(it)
                elif isinstance(node, Call):
                    for a in node.args:
                        walk(a)
                elif isinstance(node, ExprStmt):
                    walk(node.expr)
                elif isinstance(node, ReturnStmt):
                    walk(node.value)
                elif isinstance(node, VarDecl):
                    if node.value is not None:
                        walk(node.value)
                elif isinstance(node, IfStmt):
                    walk(node.cond)
                    for st in node.then_block:
                        walk(st)
                    for st in node.else_block:
                        walk(st)
                elif isinstance(node, ForStmt):
                    walk(node.iterable)
                    for st in node.body:
                        walk(st)
                elif isinstance(node, WhileStmt):
                    walk(node.cond)
                    for st in node.body:
                        walk(st)

            for st in fn.node.body:
                walk(st)
            return bool(found)

        for name, fn in self.functions.items():
            if getattr(fn, 'is_extern', False):
                continue
            arg_lists = sites.get(name, [])
            for i in range(len(fn.params)):
                if fn.annotated[i]:
                    continue   # the annotation pins the parameter type
                types = [al[i] for al in arg_lists if i < len(al)]
                # a pmap/preduce list element type pins an Any param
                if i < 2 and len(fn.params) > i and fn.param_types[i] \
                        is not None and fn.param_types[i].kind != 'Any':
                    types = types + [fn.param_types[i]]
                if not types:
                    if body_uses_list(fn, fn.params[i].name):
                        fn.param_types[i] = Ty('List', ANY)
                    elif body_calls_param(fn, fn.params[i].name):
                        fn.param_types[i] = Ty('Func', None)
                    else:
                        fn.param_types[i] = ANY
                    continue
                merged = types[0]
                for t in types[1:]:
                    merged = join_types(merged, t)
                if merged is not None and merged.kind != 'List' and \
                        body_uses_list(fn, fn.params[i].name):
                    merged = Ty('List', merged)
                if merged is None or merged.kind != 'Func':
                    if body_calls_param(fn, fn.params[i].name):
                        fn.param_types[i] = Ty('Func', None)
                        continue
                fn.param_types[i] = merged if merged is not None else ANY
        # refine Func param element from the call-site arg names
        for name, fn in self.functions.items():
            arg_lists = sites.get(name, [])
            for i in range(len(fn.params)):
                if fn.param_types[i] is not None and fn.param_types[i].kind == 'Func':
                    for al, call_node in zip(arg_lists, sites.get(name, [])):
                        pass
                    cands = [a for a in self._func_arg_names(name, i)
                             if a in self.functions]
                    if cands:
                        fn.param_types[i] = Ty('Func', cands[0])

        for fn in self.functions.values():
            if getattr(fn, 'is_extern', False):
                continue
            if fn.name in self._deferred_kernel_fns and \
                    len(fn.params) == 1 and fn.param_types[0].kind == 'Any':
                continue  # pinned + body-checked by _recheck_kernel_site
            body_scope = Scope(top_scope)
            for i, p in enumerate(fn.params):
                body_scope.declare_var(p.name, fn.param_types[i], p, const=p.const)
            try:
                self._check_function_body(fn, body_scope)
            except PoetError as first:
                if len(fn.params) != 2 or fn.name not in self._preduce_kernel_fns \
                        or getattr(fn.params[0], 'ty_name', None) is not None \
                        or fn.param_types[0].kind != fn.param_types[1].kind:
                    raise
                # a mixed reducer: the accumulator param cannot take the
                # element type - retry with it unpinned; its type is the
                # kernel's return or an explicit annotation
                fn.param_types[0] = ANY
                retry_scope = Scope(top_scope)
                for i, p in enumerate(fn.params):
                    retry_scope.declare_var(p.name, fn.param_types[i], p,
                                            const=p.const)
                try:
                    self._check_function_body(fn, retry_scope)
                except PoetError:
                    raise first

        # re-type user calls now that every return type is known
        self._retype_calls_stmt_all(self.program, top_scope)
        self._check_thread_kernels()
        # propagate re-typed initializers to their variables. Join, do not
        # overwrite: an empty-list initializer re-types as List<Any> and must
        # not erase the element type already refined by push/insert (an empty
        # list declared then pushed to emitted the wrong C header type).
        for node in self.program:
            if isinstance(node, VarDecl) and node.value is not None:
                vt = getattr(node.value, '_ty', None)
                if vt is not None and vt.kind != 'Any':
                    merged = join_types(node._ty, vt) if node._ty is not None else vt
                    node._ty = merged if merged is not None else vt
                    info = top_scope.lookup_var(node.name)
                    if info is not None:
                        info.ty = node._ty
        # second chance for kernel sites: a list element that only became
        # final after the bodies were checked (another kernel's result) pins
        # the kernel parameter now, and the kernel body is re-checked so its
        # return type reflects the pinned parameter
        pending, self._pending_kernels = self._pending_kernels, []
        for knode in pending:
            self._recheck_kernel_site(knode, top_scope)
        # preduce kernels: the accumulator param takes the kernel's own
        # return type once the body has inferred it
        for pname in self._preduce_kernel_fns:
            pfn = self.functions.get(pname)
            if pfn is None or len(pfn.params) != 2:
                continue
            if pfn.param_types[0].kind == 'Any' and pfn.return_ty is not None \
                    and pfn.return_ty.kind not in ('Void', 'Any'):
                pfn.param_types[0] = pfn.return_ty
                pfn._pmap_pinned = True

        # a second retype pass now that every variable's type is final: Name
        # and Index nodes pick up the refined list element types
        self._retype_calls_stmt_all(self.program, top_scope)
        # and propagate once more: a join over a handle variable only
        # learns the task's return type in the second retype round
        for node in self.program:
            if isinstance(node, VarDecl) and node.value is not None:
                vt = getattr(node.value, '_ty', None)
                if vt is not None and vt.kind != 'Any':
                    merged = join_types(node._ty, vt) if node._ty is not None else vt
                    node._ty = merged if merged is not None else vt
        # final refresh: Name references pick up the now-final var types
        # (len/log on a joined list or string need the element kind)
        self._retype_calls_stmt_all(self.program, top_scope)

    def _retype_calls_stmt_all(self, statements, scope):
        for st in statements:
            self._retype_calls_stmt(st, scope)

    def _retype_calls_stmt(self, stmt, scope):
        if isinstance(stmt, VarDecl):
            if stmt.value is not None:
                self._retype_calls_expr(stmt.value, scope)
        elif isinstance(stmt, ConstDecl):
            self._retype_calls_expr(stmt.value, scope)
        elif isinstance(stmt, ExprStmt):
            self._retype_calls_expr(stmt.expr, scope)
        elif isinstance(stmt, ReturnStmt):
            self._retype_calls_expr(stmt.value, scope)
        elif isinstance(stmt, IfStmt):
            self._retype_calls_expr(stmt.cond, scope)
            inner = scope.enter_block()
            for st in stmt.then_block:
                self._retype_calls_stmt(st, inner)
            for st in stmt.else_block:
                self._retype_calls_stmt(st, inner)
        elif isinstance(stmt, ForStmt):
            self._retype_calls_expr(stmt.iterable, scope)
            inner = scope.enter_block()
            inner.declare_var(stmt.var, INT if self._retype_iter_kind(stmt, scope) == 'Range' else
                              getattr(stmt.iterable, '_ty', Ty('List', INT)).element, stmt)
            for st in stmt.body:
                self._retype_calls_stmt(st, inner)
        elif isinstance(stmt, WhileStmt):
            self._retype_calls_expr(stmt.cond, scope)
            inner = scope.enter_block()
            for st in stmt.body:
                self._retype_calls_stmt(st, inner)

    def _retype_iter_kind(self, stmt, scope):
        it = stmt.iterable
        return 'Range' if isinstance(it, Call) and it.func == 'range' else 'List'

    def _retype_calls_expr(self, node, scope):
        if isinstance(node, Call):
            for a in node.args:
                self._retype_calls_expr(a, scope)
            fn = self.functions.get(node.func)
            if fn is not None and fn.return_ty is not None:
                node._ty = fn.return_ty
            if node.func == 'join' and len(node.args) == 1:
                spawn_call = node.args[0]
                sf = getattr(spawn_call, '_spawn_fn', None)
                if sf is not None and sf.return_ty is not None:
                    node._ty = sf.return_ty
                elif isinstance(spawn_call, Name):
                    info = scope.lookup_var(spawn_call.name)
                    ht = info.ty if info is not None else None
                    if ht is not None and ht.kind == 'Handle' and ht.element is not None:
                        node._ty = ht.element
            if node.func == 'spawn' and len(node.args) >= 1:
                sf = self.functions.get(node.args[0].name) \
                    if isinstance(node.args[0], Name) else None
                if sf is not None and sf.return_ty is not None:
                    node._ty = Ty('Handle', sf.return_ty)
            if node.func == 'pmap' and len(node.args) == 2:
                sf = self.functions.get(node.args[0].name) \
                    if isinstance(node.args[0], Name) else None
                if sf is not None and sf.return_ty is not None:
                    node._ty = Ty('List', sf.return_ty)
            if node.func == 'preduce' and len(node.args) == 2:
                sf = self.functions.get(node.args[0].name) \
                    if isinstance(node.args[0], Name) else None
                if sf is not None and sf.return_ty is not None:
                    node._ty = sf.return_ty
            return
        if isinstance(node, SpawnExpr):
            for a in node.args:
                self._retype_calls_expr(a, scope)
            sf = self.functions.get(node.fn)
            if sf is not None and sf.return_ty is not None:
                node._ty = Ty('Handle', sf.return_ty)
            return
        if isinstance(node, Binary):
            self._retype_calls_expr(node.left, scope)
            self._retype_calls_expr(node.right, scope)
            return
        if isinstance(node, Unary):
            self._retype_calls_expr(node.operand, scope)
            return
        if isinstance(node, Ternary):
            self._retype_calls_expr(node.cond, scope)
            self._retype_calls_expr(node.then, scope)
            self._retype_calls_expr(node.else_, scope)
            return
        if isinstance(node, InterpStr):
            for kind, part in node.parts:
                if kind == 'expr':
                    self._retype_calls_expr(part, scope)
            self._check_interp_str(node, scope, strict=True)
            return
        if isinstance(node, ListLit):
            for it in node.items:
                self._retype_calls_expr(it, scope)
            return
        if isinstance(node, Index):
            self._retype_calls_expr(node.base, scope)
            self._retype_calls_expr(node.index, scope)
            bt = getattr(node.base, '_ty', None)
            if bt is None or bt.kind != 'List' or bt.element is None \
                    or bt.element.kind == 'Any':
                decl = self.top_vars.get(node.base.name) \
                    if isinstance(node.base, Name) else None
                if decl is not None:
                    bt = getattr(decl, '_ty', None)
                if bt is not None and bt.kind == 'List':
                    node.base._ty = bt
            if bt is not None and bt.kind == 'List':
                node._ty = bt.element if bt.element is not None else ANY
            return
        if isinstance(node, Name):
            # refresh a stale top-level var type (a later kernel refined it)
            if node.name in self.top_vars:
                decl = self.top_vars[node.name]
                dt = getattr(decl, '_ty', None)
                if dt is not None and dt != getattr(node, '_ty', None):
                    node._ty = dt
            return
        if isinstance(node, Member):
            self._retype_calls_expr(node.obj, scope)
            ot = getattr(node.obj, '_ty', None)
            if ot is not None and ot.kind == 'Struct':
                node._ty = self.struct_field_ty(
                    self.structs.get(ot.element), node.field, node.obj)
            elif ot is not None and ot.kind not in ('Any', 'Handle'):
                # the base was a deferred kernel result at check time and
                # its element type only became final now
                raise PoetError(
                    f'field access requires a struct (got {ot})',
                    node.line, node.col, 'semantic')
            return

    def _check_function_body(self, fn, scope):
        prev_fn = self.current_fn
        self.current_fn = fn
        try:
            return self._check_function_body_inner(fn, scope)
        finally:
            self.current_fn = prev_fn

    def _check_function_body_inner(self, fn, scope):
        explicit_ret = None
        last_ty = None
        last_is_expr = False
        for st in fn.node.body:
            t = self.type_check_statement(st, scope)
            if isinstance(st, ReturnStmt):
                explicit_ret = t if explicit_ret is None else join_types(explicit_ret, t)
            elif isinstance(st, ExprStmt):
                last_ty = t
                last_is_expr = True
            elif isinstance(st, VarDecl) and st.value is None:
                # bare 'x;' as the last statement: implicit return of x
                if st is fn.node.body[-1]:
                    last_ty = t
                    last_is_expr = True
                    st._bare_return = True
            else:
                last_ty = None
                last_is_expr = False
        if explicit_ret is not None:
            fn.return_ty = explicit_ret
        elif last_is_expr and last_ty is not None and last_ty.kind != 'Void':
            fn.return_ty = last_ty
        else:
            fn.return_ty = VOID

    # -- statements --
    def type_check_statement(self, node, scope):
        prev_depth = getattr(self, 'loop_depth', 0)
        try:
            return self._type_check_statement_inner(node, scope)
        finally:
            self.loop_depth = prev_depth

    def _type_check_statement_inner(self, node, scope):
        if isinstance(node, ImportStmt):
            return VOID
        if isinstance(node, ConstDecl):
            return self.type_check_expr(node.value, scope)
        if isinstance(node, StructDecl):
            return VOID
        if isinstance(node, VarDecl):
            if node.value is None:
                existing = scope.lookup_var(node.name)
                if existing is None:
                    raise PoetError(f"variable '{node.name}' is undefined", node.line, node.col, 'semantic')
                return existing.ty  # bare repeat of an existing var: no-op
            t = self.type_check_expr(node.value, scope)
            existing = scope.lookup_var(node.name)
            if existing is not None:
                # assignment to an existing variable (doc style: a: b;)
                merged = join_types(existing.ty, t)
                if merged is None:
                    raise PoetError(f"cannot assign {t} to {existing.ty} (variable '{node.name}')",
                                    node.line, node.col, 'semantic')
                existing.ty = merged
                node._ty = merged
                node._is_assign = True
                # The declared C type of a variable is the joined type of
                # every assignment to it (Int -> Float widens to double);
                # keeping the old type would silently truncate the value.
                dnode = getattr(existing, 'node', None)
                if isinstance(dnode, VarDecl) and merged is not None:
                    dnode._ty = merged
                if isinstance(node.value, ListLit):
                    node._list_len = len(node.value.items)
                return merged
            node._ty = t
            node._is_assign = False
            if isinstance(node.value, ListLit):
                node._list_len = len(node.value.items)
            scope.declare_var(node.name, t, node)
            return t
        if isinstance(node, FuncDecl):
            return VOID
        if isinstance(node, BreakStmt):
            if self.loop_depth <= 0:
                raise PoetError('break outside a loop', node.line, node.col, 'semantic')
            return VOID
        if isinstance(node, ContinueStmt):
            if self.loop_depth <= 0:
                raise PoetError('continue outside a loop', node.line, node.col, 'semantic')
            return VOID
        if isinstance(node, SwitchStmt):
            st = self.type_check_expr(node.subject, scope)
            for value, body in node.cases:
                vt = self.type_check_expr(value, scope)
                merged = join_types(st, vt)
                if merged is None:
                    raise PoetError(f"case value type {vt} does not match subject type {st}",
                                    node.line, node.col, 'semantic')
                self.type_check_block(body, scope.enter_block())
            return VOID
        if isinstance(node, IfStmt):
            c = self.type_check_expr(node.cond, scope)
            if c.kind != 'Bool' and c.kind != 'Any':
                raise PoetError(f'condition must be Bool (got {c})', node.line, node.col, 'semantic')
            self.type_check_block(node.then_block, scope.enter_block())
            if node.else_block:
                self.type_check_block(node.else_block, scope.enter_block())
            return VOID
        if isinstance(node, ForStmt):
            it = self.type_check_iterable(node.iterable, scope)
            loop_ty = INT if it == 'Range' else it.element
            loop_scope = scope.enter_block()
            loop_scope.declare_var(node.var, loop_ty, node)
            self.loop_depth = getattr(self, 'loop_depth', 0) + 1
            try:
                self.type_check_block(node.body, loop_scope)
            finally:
                self.loop_depth -= 1
            return VOID
        if isinstance(node, WhileStmt):
            c = self.type_check_expr(node.cond, scope)
            if c.kind != 'Bool' and c.kind != 'Any':
                raise PoetError(f'condition must be Bool (got {c})', node.line, node.col, 'semantic')
            self.loop_depth = getattr(self, 'loop_depth', 0) + 1
            try:
                self.type_check_block(node.body, scope.enter_block())
            finally:
                self.loop_depth -= 1
            return VOID
        if isinstance(node, ReturnStmt):
            return self.type_check_expr(node.value, scope)
        if isinstance(node, ExprStmt):
            return self.type_check_expr(node.expr, scope)
        if isinstance(node, ExternDecl):
            return VOID   # registered in analyze(); nothing to check
        raise PoetError(f'unhandled statement {type(node).__name__}', node.line, node.col, 'semantic')

    def type_check_block(self, statements, scope):
        for st in statements:
            self.type_check_statement(st, scope)

    def type_check_iterable(self, node, scope):
        if isinstance(node, Call) and node.func == 'range':
            if len(node.args) != 2:
                raise PoetError('range() expects 2 arguments', node.line, node.col, 'semantic')
            a = self.type_check_expr(node.args[0], scope)
            b = self.type_check_expr(node.args[1], scope)
            if not (a.is_numeric() or a.kind == 'Any') or not (b.is_numeric() or b.kind == 'Any'):
                raise PoetError('range() expects numeric arguments', node.line, node.col, 'semantic')
            return 'Range'
        t = self.type_check_expr(node, scope)
        if t.kind == 'List':
            return t
        raise PoetError(f'unsupported iterable (got {t}); expected range(start, end) or a list',
                        node.line, node.col, 'semantic')

    # -- expressions --
    def type_check_expr(self, node, scope):
        t = self._type_check_expr_inner(node, scope)
        node._ty = t
        self._fold_const_value(node)
        return t

    def struct_field_ty(self, decl, field, obj_node):
        """Field type: positional inference from the initializing StructInit,
        else Any. Mutates nothing."""
        if field not in decl.fields:
            return ANY
        idx = decl.fields.index(field)
        fts = getattr(decl, '_field_types', None)
        init = None
        if isinstance(obj_node, Name):
            init = self._find_struct_init(obj_node.name)
        elif isinstance(obj_node, StructInit):
            init = obj_node
        if init is None:
            if fts is not None and idx in fts:
                return fts[idx]
            return ANY
        if idx < len(init.values):
            vt = getattr(init.values[idx], '_ty', None)
            if vt is not None and vt.kind != 'Any':
                return vt
        if fts is not None and idx in fts:
            return fts[idx]
        return ANY

    def _remember_field_write(self, sname, member, ty):
        """Record the refined type of a field on the base variable's init."""
        obj = member.obj
        if not isinstance(obj, Name):
            return
        init = self._find_struct_init(obj.name)
        if init is None:
            return
        decl = self.structs.get(sname)
        if decl is None:
            return
        idx = decl.fields.index(member.field)
        while len(init.values) < len(decl.fields):
            init.values.append(None)
        if init.values[idx] is None or not isinstance(init.values[idx], Node):
            # store a marker node carrying the type
            marker = Name(member.line, member.col, name='')
            marker._ty = ty
            marker._marker = True
            init.values[idx] = marker
        elif getattr(init.values[idx], '_marker', False):
            init.values[idx]._ty = ty

    def _find_struct_init(self, var_name):
        """Find the StructInit that initialized a top-level or local variable."""
        top = self.top_vars.get(var_name)
        if top is not None and isinstance(top.value, StructInit):
            return top.value
        # search function bodies / statement list for 'var_name: Struct { ... };'
        stack = list(self.program)
        while stack:
            node = stack.pop()
            if isinstance(node, VarDecl) and node.name == var_name and \
                    isinstance(node.value, StructInit):
                return node.value
            if isinstance(node, FuncDecl):
                stack.extend(node.body)
            elif isinstance(node, IfStmt):
                stack.extend(node.then_block); stack.extend(node.else_block)
            elif isinstance(node, ForStmt):
                stack.extend(node.body)
            elif isinstance(node, WhileStmt):
                stack.extend(node.body)
        return None

    def _fold_const_value(self, node):
        if isinstance(node, IntLit):
            node._const_value = node.value
        elif isinstance(node, Unary) and node.op == '-' and \
                isinstance(node.operand, IntLit):
            node._const_value = -node.operand.value
        elif isinstance(node, Binary) and node.op in ('+', '-', '*') and \
                isinstance(node.left, IntLit) and isinstance(node.right, IntLit):
            if node.op == '+':
                node._const_value = node.left.value + node.right.value
            elif node.op == '-':
                node._const_value = node.left.value - node.right.value
            else:
                node._const_value = node.left.value * node.right.value

    def _check_interp_str(self, node, scope, strict=False):
        """Validate an InterpStr: every hole must be a scalar the str() builtin
        accepts (Int, Float, String, Bool). The first analysis pass runs with
        strict=False because user-function return types are only known after
        inference; the retype pass re-runs this with strict=True so a hole that
        is still Any/Void/List/struct is rejected before codegen."""
        for kind, part in node.parts:
            if kind == 'expr':
                ty = self.type_check_expr(part, scope)
                if ty.kind not in ('Int', 'Float', 'String', 'Bool') and not (
                        not strict and ty.kind == 'Any'):
                    raise PoetError(
                        f"string interpolation '{{...}}' expects Int, Float, String or Bool "
                        f'(got {ty})', self.file, node.line, node.col, 'semantic')
        return STRING

    def _type_check_expr_inner(self, node, scope):
        if isinstance(node, IntLit):
            return INT
        if isinstance(node, FloatLit):
            return FLOAT
        if isinstance(node, StrLit):
            return STRING
        if isinstance(node, InterpStr):
            return self._check_interp_str(node, scope)
        if isinstance(node, BoolLit):
            return BOOL
        if isinstance(node, ListLit):
            if not node.items:
                return Ty('List', ANY)
            merged = None
            for it in node.items:
                t = self.type_check_expr(it, scope)
                if t.kind == 'List':
                    raise PoetError('nested list literals are not supported',
                                    it.line, it.col, 'semantic')
                merged = t if merged is None else join_types(merged, t)
            if merged is None:
                raise PoetError('elements of a list literal must have compatible types',
                                node.line, node.col, 'semantic')
            return Ty('List', merged)
        if isinstance(node, Name):
            if node.name in self.consts:
                cty = getattr(self.consts[node.name], '_cty', None)
                return cty if cty is not None else ANY
            if node.name in self.functions:
                return Ty('Func', node.name)
            info = scope.lookup_var(node.name)
            if info is not None:
                return info.ty
            raise PoetError(f"variable '{node.name}' is undefined", node.line, node.col, 'semantic')
        if isinstance(node, Unary):
            t = self.type_check_expr(node.operand, scope)
            if node.op == '!':
                if t.kind != 'Bool' and t.kind != 'Any':
                    raise PoetError(f"operator '!' requires a Bool operand (got {t})",
                                    node.line, node.col, 'semantic')
                return BOOL
            if node.op == '-':
                if not t.is_numeric() and t.kind != 'Any':
                    raise PoetError(f"operator '-' requires a numeric operand (got {t})",
                                    node.line, node.col, 'semantic')
                return FLOAT if t.kind == 'Float' else INT
            raise PoetError(f'unsupported unary operator {node.op}', node.line, node.col, 'semantic')
        if isinstance(node, Binary):
            left = self.type_check_expr(node.left, scope)
            right = self.type_check_expr(node.right, scope)
            op = node.op
            if op == '::':
                if isinstance(node.left, Member):
                    ot = self.type_check_expr(node.left.obj, scope)
                    if ot is not None and ot.kind != 'Struct' and \
                            self._member_base_deferrable(node.left.obj):
                        node.left._member_deferred = True
                        return self.type_check_expr(node.right, scope)
                    if ot.kind != 'Struct':
                        raise PoetError(f'writing a field requires a struct (got {ot})',
                                        node.line, node.col, 'semantic')
                    decl = self.structs.get(ot.element)
                    if decl is None or node.left.field not in decl.fields:
                        raise PoetError(f"struct '{ot.element}' has no field '{node.left.field}'",
                                        node.line, node.col, 'semantic')
                    vt = self.type_check_expr(node.right, scope)
                    ft = self.struct_field_ty(decl, node.left.field, node.left.obj)
                    merged = join_types(ft, vt)
                    if merged is None:
                        raise PoetError(f'field {node.left.field!r} of {ot.element} is '
                                        f'{ft}; cannot store {vt}',
                                        node.line, node.col, 'semantic')
                    self._remember_field_write(ot.element, node.left, merged)
                    return vt
                if isinstance(node.left, Index):
                    bt = self.type_check_expr(node.left.base, scope)
                    it = self.type_check_expr(node.left.index, scope)
                    if isinstance(node.left.base, Name):
                        cinfo = scope.lookup_var(node.left.base.name)
                        if node.left.base.name in self.consts or \
                                (cinfo is not None and getattr(cinfo, 'const', False)):
                            raise PoetError(
                                f"cannot modify elements of const list '{node.left.base.name}'",
                                node.line, node.col, 'semantic')
                    if bt.kind != 'List':
                        raise PoetError(f'element assignment requires a list (got {bt})',
                                        node.line, node.col, 'semantic')
                    if not (it.is_numeric() or it.kind == 'Any'):
                        raise PoetError(f'index must be Int (got {it})',
                                        node.line, node.col, 'semantic')
                    vt = self.type_check_expr(node.right, scope)
                    elem = bt.element if bt.element is not None else ANY
                    merged = join_types(elem, vt)
                    if merged is None:
                        raise PoetError(f'cannot store {vt} in list of {elem}',
                                        node.line, node.col, 'semantic')
                    return vt
                if not isinstance(node.left, Name):
                    raise PoetError('assignment target must be a variable name',
                                    node.line, node.col, 'semantic')
                info = scope.lookup_var(node.left.name)
                if info is None:
                    raise PoetError(f"variable '{node.left.name}' is undefined",
                                    node.line, node.col, 'semantic')
                if info.ty.kind == 'List' or right.kind == 'List':
                    if right.kind == 'List' and info.ty.kind != 'List':
                        raise PoetError(f"cannot assign a list to '{node.left.name}'; "
                                        'declare it as a list first',
                                        node.line, node.col, 'semantic')
                    if info.ty.kind == 'List' and right.kind != 'List':
                        raise PoetError(f"cannot assign {right} to list '{node.left.name}'",
                                        node.line, node.col, 'semantic')
                    if right.kind == 'List':
                        if info.ty.element is not None and info.ty.element.kind == 'Any' \
                                and right.element is not None and right.element.kind != 'Any':
                            # refine an empty-list variable's element type
                            info.ty = Ty('List', right.element)
                            if info.node is not None:
                                info.node._ty = info.ty
                        else:
                            info.ty = right
                    return info.ty
                if info.ty.kind == 'Void':
                    raise PoetError(f"cannot assign to Void variable '{node.left.name}'",
                                    node.line, node.col, 'semantic')
                merged = join_types(info.ty, right)
                if merged is None:
                    raise PoetError(f"cannot assign {right} to {info.ty} (variable '{node.left.name}')",
                                    node.line, node.col, 'semantic')
                info.ty = merged
                # widen the declaration's C type too (Int -> Float) so the
                # emitted variable can hold the joined value.
                if isinstance(info.node, VarDecl):
                    info.node._ty = merged
                return merged
            if op == '+':
                if left.kind == 'String' and right.kind == 'String':
                    return STRING
                if (left.kind == 'String' and right.kind == 'Any') or \
                        (left.kind == 'Any' and right.kind == 'String'):
                    return STRING
                merged = numeric_promote(left, right)
                if merged is None:
                    raise PoetError(f"operator '+' cannot be applied to {left} and {right}",
                                    node.line, node.col, 'semantic')
                return merged
            if op in ('-', '*'):
                merged = numeric_promote(left, right)
                if merged is None:
                    raise PoetError(f"operator '{op}' cannot be applied to {left} and {right}",
                                    node.line, node.col, 'semantic')
                return merged
            if op == '/':
                merged = numeric_promote(left, right)
                if merged is None:
                    raise PoetError(f"operator '/' cannot be applied to {left} and {right}",
                                    node.line, node.col, 'semantic')
                return merged
            if op == '%':
                if left.kind == 'Float' or right.kind == 'Float':
                    raise PoetError("operator '%' requires Int operands", node.line, node.col, 'semantic')
                merged = numeric_promote(left, right)
                if merged is None or merged.kind == 'Float':
                    raise PoetError(f"operator '%' cannot be applied to {left} and {right}",
                                    node.line, node.col, 'semantic')
                return INT
            if op in ('==', '!='):
                if left.kind == 'List' or right.kind == 'List':
                    raise PoetError(f"operator '{op}' cannot compare lists", node.line, node.col, 'semantic')
                merged = join_types(left, right)
                if merged is None:
                    raise PoetError(f"operator '{op}': incompatible types {left} and {right}",
                                    node.line, node.col, 'semantic')
                return BOOL
            if op in ('<', '<=', '>', '>='):
                if left.kind == 'String' and right.kind == 'String':
                    return BOOL
                if not (left.is_numeric() and right.is_numeric()) and \
                        left.kind != 'Any' and right.kind != 'Any':
                    raise PoetError(f"operator '{op}' cannot be applied to {left} and {right}",
                                    node.line, node.col, 'semantic')
                return BOOL
            if op in ('&&', '||'):
                if left.kind != 'Bool' and left.kind != 'Any':
                    raise PoetError(f"operator '{op}' requires Bool operands (got {left})",
                                    node.line, node.col, 'semantic')
                if right.kind != 'Bool' and right.kind != 'Any':
                    raise PoetError(f"operator '{op}' requires Bool operands (got {right})",
                                    node.line, node.col, 'semantic')
                return BOOL
            raise PoetError(f'unsupported binary operator {op}', node.line, node.col, 'semantic')
        if isinstance(node, Index):
            bt = self.type_check_expr(node.base, scope)
            it = self.type_check_expr(node.index, scope)
            if bt.kind != 'List' and bt.kind != 'Any':
                raise PoetError(f'indexing requires a list (got {bt})', node.line, node.col, 'semantic')
            if not (it.is_numeric() or it.kind == 'Any'):
                raise PoetError(f'index must be Int (got {it})', node.line, node.col, 'semantic')
            elem = bt.element if bt.element is not None else ANY
            if isinstance(node.base, Name):
                # compile-time bounds check only for fixed-size lists
                # (const lists and static 'x!:' lists); dynamic lists check at runtime
                length = None
                if node.base.name in self.consts:
                    cval = getattr(self.consts[node.base.name], '_value', None)
                    if isinstance(cval, list):
                        length = len(cval)
                else:
                    info = scope.lookup_var(node.base.name)
                    if info is not None and info.node is not None and \
                            getattr(info.node, 'static', False):
                        length = getattr(info.node, '_list_len', None)
                idx = getattr(node.index, '_const_value', None)
                if idx is not None and length is not None and not (0 <= idx < length):
                    raise PoetError(f'index {idx} out of bounds for list of length {length}',
                                    node.line, node.col, 'semantic')
            return elem
        if isinstance(node, Member):
            ot = self.type_check_expr(node.obj, scope)
            if ot is None or ot.kind == 'Any' or (
                    ot.kind == 'List' and ot.element is not None
                    and ot.element.kind == 'Any'):
                # a stale/unknown base (e.g. a refined kernel result): pick
                # up the final variable type before rejecting
                base = node.obj
                if isinstance(base, Index):
                    inner = base.base
                    if isinstance(inner, Name) and inner.name in self.top_vars:
                        lt = getattr(self.top_vars[inner.name], '_ty', None)
                        if lt is not None and lt.kind == 'List':
                            ot = lt.element
                            node.obj._ty = ot
                elif isinstance(base, Name) and base.name in self.top_vars:
                    ot = getattr(self.top_vars[base.name], '_ty', None) or ot
                    node.obj._ty = ot
            if ot is None or ot.kind != 'Struct':
                if self._member_base_is_kernel(node.obj):
                    return ANY  # strict check happens in the retype pass
                if self._member_base_deferrable(node.obj):
                    # top-level initializers are checked before statements
                    # run, so a push-refined list still looks Any here;
                    # defer the field check until the types are final
                    node._member_deferred = True
                    return ANY
                raise PoetError(f"field access requires a struct (got {ot})",
                                node.line, node.col, 'semantic')
            decl = self.structs.get(ot.element)
            if decl is None:
                raise PoetError(f"unknown struct '{ot.element}'", node.line, node.col, 'semantic')
            if node.field not in decl.fields:
                raise PoetError(f"struct '{decl.name}' has no field '{node.field}'",
                                node.line, node.col, 'semantic')
            return self.struct_field_ty(decl, node.field, node.obj)
        if isinstance(node, StructInit):
            decl = self.structs.get(node.sname)
            if decl is None:
                raise PoetError(f"unknown struct '{node.sname}'", node.line, node.col, 'semantic')
            if len(node.values) != len(decl.fields):
                raise PoetError(f"struct '{decl.name}' expects {len(decl.fields)} value(s), "
                                f'got {len(node.values)}', node.line, node.col, 'semantic')
            fts = getattr(decl, '_field_types', None)
            if fts is None:
                fts = {}
                decl._field_types = fts
            for i, v in enumerate(node.values):
                vt = self.type_check_expr(v, scope)
                cur = fts.get(i)
                if cur is None:
                    fts[i] = vt
                else:
                    merged = join_types(cur, vt)
                    if merged is not None:
                        fts[i] = merged
            return Ty('Struct', decl.name)
        if isinstance(node, Ternary):
            c = self.type_check_expr(node.cond, scope)
            t = self.type_check_expr(node.then, scope)
            e = self.type_check_expr(node.else_, scope)
            if c.kind != 'Bool' and c.kind != 'Any':
                raise PoetError(f'ternary condition must be Bool (got {c})', node.line, node.col, 'semantic')
            merged = join_types(t, e)
            if merged is None:
                raise PoetError(f'ternary branches have incompatible types {t} and {e}',
                                node.line, node.col, 'semantic')
            return merged
        if isinstance(node, Call):
            if node.func == 'log':
                if len(node.args) != 1:
                    raise PoetError('log() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind not in ('Int', 'Float', 'String', 'Bool', 'Any'):
                    raise PoetError(f'log() expects Int, Float, String or Bool (got {t})',
                                    node.line, node.col, 'semantic')
                node._arg_types = [t]
                return VOID
            if node.func == 'len':
                if len(node.args) != 1:
                    raise PoetError('len() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind not in ('List', 'String', 'Any'):
                    raise PoetError(f'len() expects a list or string (got {t})',
                                    node.line, node.col, 'semantic')
                return INT
            if node.func == 'ok':
                if len(node.args) != 1:
                    raise PoetError('ok() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if not (t.is_numeric() or t.kind in ('Any',)):
                    raise PoetError(f'ok() expects a numeric value (got {t})',
                                    node.line, node.col, 'semantic')
                return RESULT
            if node.func == 'fail':
                if len(node.args) != 1:
                    raise PoetError('fail() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind != 'String':
                    raise PoetError(f'fail() expects a string message (got {t})',
                                    node.line, node.col, 'semantic')
                return RESULT
            if node.func == 'unwrap':
                if len(node.args) != 1:
                    raise PoetError('unwrap() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind != 'Result' and t.kind != 'Any':
                    raise PoetError(f'unwrap() expects a Result (got {t})',
                                    node.line, node.col, 'semantic')
                return INT
            if node.func == 'is_ok':
                if len(node.args) != 1:
                    raise PoetError('is_ok() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind != 'Result' and t.kind != 'Any':
                    raise PoetError(f'is_ok() expects a Result (got {t})',
                                    node.line, node.col, 'semantic')
                return BOOL
            if node.func == 'err_of':
                if len(node.args) != 1:
                    raise PoetError('err_of() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind != 'Result' and t.kind != 'Any':
                    raise PoetError(f'err_of() expects a Result (got {t})',
                                    node.line, node.col, 'semantic')
                return STRING
            if node.func == 'find':
                if len(node.args) != 2:
                    raise PoetError('find() expects exactly 2 arguments', node.line, node.col, 'semantic')
                a = self.type_check_expr(node.args[0], scope)
                b = self.type_check_expr(node.args[1], scope)
                if a.kind != 'String' or b.kind != 'String':
                    raise PoetError(f'find() expects two strings (got {a}, {b})',
                                    node.line, node.col, 'semantic')
                return INT
            if node.func == 'slice':
                if len(node.args) != 3:
                    raise PoetError('slice() expects exactly 3 arguments', node.line, node.col, 'semantic')
                a = self.type_check_expr(node.args[0], scope)
                b = self.type_check_expr(node.args[1], scope)
                c = self.type_check_expr(node.args[2], scope)
                if a.kind != 'String':
                    raise PoetError(f'slice() expects a string (got {a})',
                                    node.line, node.col, 'semantic')
                if not (b.is_numeric() or b.kind == 'Any') or not (c.is_numeric() or c.kind == 'Any'):
                    raise PoetError('slice() indexes must be Int', node.line, node.col, 'semantic')
                return STRING
            if node.func == 'str':
                if len(node.args) != 1:
                    raise PoetError('str() expects exactly 1 argument', node.line, node.col, 'semantic')
                t = self.type_check_expr(node.args[0], scope)
                if t.kind not in ('Int', 'Float', 'String', 'Bool', 'Any'):
                    raise PoetError(f'str() expects Int, Float, String or Bool (got {t})',
                                    node.line, node.col, 'semantic')
                return STRING
            if node.func == 'range':
                if len(node.args) != 2:
                    raise PoetError('range() expects exactly 2 arguments', node.line, node.col, 'semantic')
                a = self.type_check_expr(node.args[0], scope)
                b = self.type_check_expr(node.args[1], scope)
                if not (a.is_numeric() or a.kind == 'Any') or not (b.is_numeric() or b.kind == 'Any'):
                    raise PoetError('range() expects numeric arguments', node.line, node.col, 'semantic')
                return Ty('List', INT)
            if node.func in MATH_BUILTINS:
                if node.func in ('pow', 'min', 'max'):
                    if len(node.args) != 2:
                        raise PoetError(f'{node.func}() expects exactly 2 arguments',
                                        node.line, node.col, 'semantic')
                elif len(node.args) != 1:
                    raise PoetError(f'{node.func}() expects exactly 1 argument',
                                    node.line, node.col, 'semantic')
                ts = [self.type_check_expr(a, scope) for a in node.args]
                for t in ts:
                    if not (t.is_numeric() or t.kind == 'Any'):
                        raise PoetError(f'{node.func}() expects numeric arguments (got {t})',
                                        node.line, node.col, 'semantic')
                if node.func == 'abs':
                    return FLOAT if ts[0].kind == 'Float' else INT
                if node.func in ('min', 'max'):
                    return numeric_promote(ts[0], ts[1])
                return FLOAT
            if node.func in BUILTINS_THREADS:
                return self._thread_builtin_check(node, scope)
            if node.func in BUILTINS_MUTATORS:
                if node.func == 'push':
                    if len(node.args) != 2:
                        raise PoetError('push() expects exactly 2 arguments', node.line, node.col, 'semantic')
                    lt = self.type_check_expr(node.args[0], scope)
                    vt = self.type_check_expr(node.args[1], scope)
                    if lt.kind != 'List':
                        raise PoetError(f'push() target must be a list (got {lt})',
                                        node.line, node.col, 'semantic')
                    elem = lt.element if lt.element is not None else ANY
                    merged = join_types(elem, vt)
                    if merged is None or not self._element_fits(elem, vt):
                        raise PoetError(f'cannot push {vt} into a list of {elem}',
                                        node.line, node.col, 'semantic')
                    if isinstance(node.args[0], Name):
                        self._check_dynamic_target(node.args[0].name, 'push into', node, scope)
                    self._refine_list_elem(node.args[0], merged, scope)
                    return VOID
                if node.func == 'pop':
                    if len(node.args) != 1:
                        raise PoetError('pop() expects exactly 1 argument', node.line, node.col, 'semantic')
                    lt = self.type_check_expr(node.args[0], scope)
                    if lt.kind != 'List':
                        raise PoetError(f'pop() target must be a list (got {lt})',
                                        node.line, node.col, 'semantic')
                    return lt.element if lt.element is not None else ANY
                if node.func == 'insert':
                    if len(node.args) != 3:
                        raise PoetError('insert() expects exactly 3 arguments', node.line, node.col, 'semantic')
                    lt = self.type_check_expr(node.args[0], scope)
                    it = self.type_check_expr(node.args[1], scope)
                    vt = self.type_check_expr(node.args[2], scope)
                    if lt.kind != 'List':
                        raise PoetError(f'insert() target must be a list (got {lt})',
                                        node.line, node.col, 'semantic')
                    if not (it.is_numeric() or it.kind == 'Any'):
                        raise PoetError(f'insert() index must be Int (got {it})',
                                        node.line, node.col, 'semantic')
                    elem = lt.element if lt.element is not None else ANY
                    merged = join_types(elem, vt)
                    if merged is None or not self._element_fits(elem, vt):
                        raise PoetError(f'cannot insert {vt} into a list of {elem}',
                                        node.line, node.col, 'semantic')
                    if isinstance(node.args[0], Name):
                        self._check_dynamic_target(node.args[0].name, 'insert into', node, scope)
                    self._refine_list_elem(node.args[0], merged, scope)
                    return VOID
                # remove
                if len(node.args) != 2:
                    raise PoetError('remove() expects exactly 2 arguments', node.line, node.col, 'semantic')
                lt = self.type_check_expr(node.args[0], scope)
                it = self.type_check_expr(node.args[1], scope)
                if lt.kind != 'List':
                    raise PoetError(f'remove() target must be a list (got {lt})',
                                    node.line, node.col, 'semantic')
                if not (it.is_numeric() or it.kind == 'Any'):
                    raise PoetError(f'remove() index must be Int (got {it})',
                                    node.line, node.col, 'semantic')
                return lt.element if lt.element is not None else ANY
            # calling a Func-typed parameter or variable
            info = scope.lookup_var(node.func)
            if info is not None and info.ty is not None and info.ty.kind == 'Func':
                target = info.ty.element
                tfn = self.functions.get(target) if target else None
                if tfn is None:
                    raise PoetError(f'cannot call function parameter {node.func!r}: '
                                    'no call-site function is known yet',
                                    node.line, node.col, 'semantic')
                if len(node.args) != len(tfn.params):
                    raise PoetError(f'call through {node.func!r} expects '
                                    f'{len(tfn.params)} argument(s), got {len(node.args)}',
                                    node.line, node.col, 'semantic')
                for i, arg in enumerate(node.args):
                    self.type_check_expr(arg, scope)
                return tfn.return_ty if tfn.return_ty is not None else ANY
            if '.' in node.func:
                mangled = node.func.replace('.', '__')
                if mangled in self._priv_names:
                    raise PoetError(f"'{node.func}' is not exported by its module",
                                    node.line, node.col, 'semantic')
                fn = self.functions.get(mangled)
                if fn is None:
                    raise PoetError(f"function '{node.func}' is not exported "
                                    f'or undefined', node.line, node.col, 'semantic')
                if len(node.args) != len(fn.params):
                    raise PoetError(f"function '{node.func}' expects {len(fn.params)} argument(s), got {len(node.args)}",
                                    node.line, node.col, 'semantic')
                for arg in node.args:
                    self.type_check_expr(arg, scope)
                return fn.return_ty if fn.return_ty is not None else ANY
            fn = self.functions.get(node.func)
            if fn is None:
                raise PoetError(f"function '{node.func}' is undefined", node.line, node.col, 'semantic')
            if len(node.args) != len(fn.params):
                raise PoetError(f"function '{node.func}' expects {len(fn.params)} argument(s), got {len(node.args)}",
                                node.line, node.col, 'semantic')
            arg_types = []
            for i, arg in enumerate(node.args):
                t = self.type_check_expr(arg, scope)
                arg_types.append(t)
                p_ty = fn.param_types[i] if i < len(fn.param_types) else ANY
                if p_ty is not None and p_ty.kind == 'Func':
                    if t.kind != 'Func':
                        raise PoetError(f'expected a function argument in call to '
                                        f"'{node.func}' (got {t})", node.line, node.col, 'semantic')
                    continue
                if p_ty is not None and p_ty.kind == 'List':
                    if t.kind != 'List':
                        raise PoetError(f"argument type {t} does not match list parameter "
                                        f"in call to '{node.func}'", node.line, node.col, 'semantic')
                    continue
                if getattr(fn, 'annotated', None) and fn.annotated[i] and \
                        p_ty is not None and t.kind != p_ty.kind:
                    raise PoetError(f"argument type {t} does not match parameter type {p_ty} "
                                    f"in call to '{node.func}'", node.line, node.col, 'semantic')
                merged = join_types(p_ty, t)
                if merged is None:
                    raise PoetError(f"argument type {t} does not match parameter type {p_ty} "
                                    f"in call to '{node.func}'", node.line, node.col, 'semantic')
            node._arg_types = arg_types
            return fn.return_ty if fn.return_ty is not None else ANY
        if isinstance(node, SpawnExpr):
            return self._thread_spawn_check(node, scope)
        raise PoetError(f'unhandled expression {type(node).__name__}', node.line, node.col, 'semantic')

    def _func_arg_names(self, fname, arg_index):
        """Collect function names passed as argument arg_index to fname."""
        names = []

        def walk(node):
            if isinstance(node, Call) and node.func == fname and \
                    arg_index < len(node.args):
                a = node.args[arg_index]
                if isinstance(a, Name) and a.name in self.functions:
                    names.append(a.name)
            if isinstance(node, Binary):
                walk(node.left); walk(node.right)
            elif isinstance(node, Unary):
                walk(node.operand)
            elif isinstance(node, Ternary):
                walk(node.cond); walk(node.then); walk(node.else_)
            elif isinstance(node, ListLit):
                for it in node.items:
                    walk(it)
            elif isinstance(node, ExprStmt):
                walk(node.expr)
            elif isinstance(node, ReturnStmt):
                walk(node.value)
            elif isinstance(node, VarDecl):
                if node.value is not None:
                    walk(node.value)
            elif isinstance(node, IfStmt):
                walk(node.cond)
                for st in node.then_block:
                    walk(st)
                for st in node.else_block:
                    walk(st)
            elif isinstance(node, ForStmt):
                walk(node.iterable)
                for st in node.body:
                    walk(st)
            elif isinstance(node, WhileStmt):
                walk(node.cond)
                for st in node.body:
                    walk(st)

        for node in self.program:
            walk(node)
        for fn in self.functions.values():
            for st in fn.node.body:
                walk(st)
        return names

    def _recheck_kernel_site(self, node, top_scope):
        """Re-run a deferred kernel site once element types are final: pin
        the kernel parameter and re-derive the kernel's return type."""
        if not isinstance(node.args[0], Name) or len(node.args) != 2:
            return
        fn = self.functions.get(node.args[0].name)
        if fn is None or len(fn.params) not in (1, 2) or \
                getattr(fn, 'is_extern', False):
            return
        if fn.param_types[-1].kind != 'Any':
            return
        lt = self.type_check_expr(node.args[1], top_scope)
        elem = lt.element if lt.kind == 'List' and lt.element is not None \
            else None
        if elem is None or elem.kind == 'Any':
            self._thread_builtin_check(node, top_scope)
            return
        fn.param_types[-1] = elem
        fn._pmap_pinned = True
        body_scope = Scope(top_scope)
        for i, p in enumerate(fn.params):
            body_scope.declare_var(p.name, fn.param_types[i], p,
                                   const=p.const)
        self._check_function_body(fn, body_scope)
        if len(fn.params) == 2 and fn.param_types[0].kind == 'Any' and \
                fn.return_ty is not None and fn.return_ty.kind != 'Void':
            # preduce accumulator param: the kernel's own return type
            fn.param_types[0] = fn.return_ty
            fn._pmap_pinned = True
        self._thread_builtin_check(node, top_scope)

    def _defer_kernel(self, node, fname, lt):
        """pmap/pfilter/preduce over a push-refined list: top-level
        initializers are type-checked before the statements run, so the
        list element was still Any here. Remember the site; analyze()
        re-runs it after the statements have refined the element type,
        which pins the kernel parameter."""
        fn = self.functions.get(fname)
        if fn is None or len(fn.params) not in (1, 2) or \
                getattr(fn, 'is_extern', False):
            return
        if fn.param_types[-1].kind == 'Any' and lt.kind == 'List' and \
                (lt.element is None or lt.element.kind == 'Any'):
            self._pending_kernels.append(node)
            self._deferred_kernel_fns.add(fname)

    def _refine_list_elem(self, arg, elem, scope):
        """Refine a bare element (Any) list variable on first push/insert."""
        if not isinstance(arg, Name):
            return
        info = scope.lookup_var(arg.name)
        if info is None or info.ty is None or info.ty.kind != 'List':
            return
        if info.ty.element is not None and info.ty.element.kind == 'Any':
            info.ty = Ty('List', elem)
            arg._ty = info.ty
            if info.node is not None:
                info.node._ty = info.ty

    @staticmethod
    def _element_fits(elem, vt):
        """True if a value of type vt may be stored in a list of `elem`.

        A list's element type is fixed by what is first written into it, so
        only an Int may widen into a Float list. Anything else (Float into
        Int, String into numbers) would silently truncate or write the wrong
        C type, so it is a compile error rather than a coercion.
        """
        if elem.kind == 'Any' or vt.kind == 'Any':
            return True
        if elem.kind == vt.kind:
            return True
        if elem.kind == 'Float' and vt.kind == 'Int':
            return True
        return False

    def _thread_spawn_check(self, node, scope):
        """Type-check a SpawnExpr (spawn fn(args) syntax)."""
        fn = self.functions.get(node.fn)
        if fn is None:
            raise PoetError(f"spawn() of undefined function '{node.fn}'",
                            node.line, node.col, 'semantic')
        if len(node.args) != len(fn.params):
            raise PoetError(
                f"spawn() of '{node.fn}' expects {len(fn.params)} "
                f'argument(s), got {len(node.args)}',
                node.line, node.col, 'semantic')
        for arg in node.args:
            self.type_check_expr(arg, scope)
        node._spawn_fn = fn
        return Ty('Handle', fn.return_ty) if fn.return_ty is not None else HANDLE

    def _thread_builtin_check(self, node, scope):
        """Type-check the thread builtins.

        spawn: arguments are deep-copied, so any type is allowed; the task
        itself is checked separately (it may not touch globals).
        join: takes a spawn handle, returns whatever the task returned.
        pmap/preduce: take a pure function and a list, return a list/value.
        """
        if node.func == 'spawn':
            if len(node.args) < 1:
                raise PoetError('spawn() expects a function and its arguments',
                                node.line, node.col, 'semantic')
            fn = self.functions.get(node.args[0].name) \
                if isinstance(node.args[0], Name) else None
            if fn is None:
                raise PoetError(
                    "spawn() expects a function name as its first argument",
                    node.line, node.col, 'semantic')
            if len(node.args) - 1 != len(fn.params):
                raise PoetError(
                    f"spawn() of '{node.args[0].name}' expects "
                    f'{len(fn.params)} argument(s), got {len(node.args) - 1}',
                    node.line, node.col, 'semantic')
            for arg in node.args[1:]:
                self.type_check_expr(arg, scope)
            node._spawn_fn = fn
            return Ty('Handle', fn.return_ty) if fn.return_ty is not None else Ty('Handle')
        if node.func == 'join':
            if len(node.args) != 1:
                raise PoetError('join() expects exactly 1 argument',
                                node.line, node.col, 'semantic')
            ht = self.type_check_expr(node.args[0], scope)
            if ht.kind != 'Handle':
                raise PoetError(f'join() expects a spawn handle (got {ht})',
                                node.line, node.col, 'semantic')
            spawn_call = node.args[0]
            fn = getattr(spawn_call, '_spawn_fn', None)
            if fn is not None and fn.return_ty is not None:
                return fn.return_ty
            if ht.element is not None:
                return ht.element
            # the task's return type is inferred later; retype pass fixes it
            return ANY
        if node.func == 'pmap':
            if len(node.args) != 2:
                raise PoetError('pmap() expects exactly 2 arguments',
                                node.line, node.col, 'semantic')
            at = self.type_check_expr(node.args[0], scope)
            lt = self.type_check_expr(node.args[1], scope)
            if at is None or at.kind != 'Func':
                raise PoetError(
                    "pmap() expects a pure function name as its first argument",
                    node.line, node.col, 'semantic')
            fname = at.element
            fn = self.functions.get(fname) if fname else None
            if fn is None:
                raise PoetError(
                    f"pmap() function '{fname}' is undefined",
                    node.line, node.col, 'semantic')
            if not fn.pure:
                raise PoetError(
                    f"function '{fname}' is not pure; pmap() runs it in "
                    'parallel, so it must be pure',
                    node.line, node.col, 'semantic')
            if len(fn.params) != 1:
                raise PoetError(
                    f"pmap() function '{fname}' must take exactly 1 "
                    f'argument (got {len(fn.params)})',
                    node.line, node.col, 'semantic')
            if lt.kind != 'List' and lt.kind != 'Any':
                raise PoetError(f'pmap() expects a list (got {lt})',
                                node.line, node.col, 'semantic')
            elem = lt.element if lt.element is not None else ANY
            self._defer_kernel(node, fname, lt)
            if lt.kind == 'List':
                # a kernel with no direct call sites keeps Any params; the
                # list's element type pins them so the body type-checks
                if fn.param_types and fn.param_types[0] is not None \
                        and fn.param_types[0].kind == 'Any':
                    fn.param_types[0] = elem
                    fn._pmap_pinned = True
            ret_ty = fn.return_ty if fn.return_ty else ANY
            if ret_ty.kind not in ('Int', 'Float', 'String', 'Struct', 'Any'):
                raise PoetError(
                    f'pmap() over a list of suffix {elem} returning {ret_ty} '
                    'is not supported yet (Int, Float and String lists of '
                    'matching pure functions)',
                    node.line, node.col, 'semantic')
            return Ty('List', ret_ty)
        if node.func == 'pfilter':
            if len(node.args) != 2:
                raise PoetError('pfilter() expects exactly 2 arguments',
                                node.line, node.col, 'semantic')
            at = self.type_check_expr(node.args[0], scope)
            lt = self.type_check_expr(node.args[1], scope)
            if at is None or at.kind != 'Func':
                raise PoetError(
                    "pfilter() expects a pure function name as its first "
                    "argument",
                    node.line, node.col, 'semantic')
            fname = at.element
            fn = self.functions.get(fname) if fname else None
            if fn is None:
                raise PoetError(f"pfilter() function '{fname}' is undefined",
                                node.line, node.col, 'semantic')
            if not fn.pure:
                raise PoetError(
                    f"function '{fname}' is not pure; pfilter() runs it in "
                    'parallel, so it must be pure',
                    node.line, node.col, 'semantic')
            if len(fn.params) != 1:
                raise PoetError(
                    f"pfilter() function '{fname}' must take exactly 1 "
                    f'argument (got {len(fn.params)})',
                    node.line, node.col, 'semantic')
            if lt.kind != 'List' and lt.kind != 'Any':
                raise PoetError(f'pfilter() expects a list (got {lt})',
                                node.line, node.col, 'semantic')
            elem = lt.element if lt.element is not None else ANY
            self._defer_kernel(node, fname, lt)
            if lt.kind == 'List':
                if fn.param_types and fn.param_types[0] is not None \
                        and fn.param_types[0].kind == 'Any':
                    fn.param_types[0] = elem
                    fn._pmap_pinned = True
            return Ty('List', elem)

        # preduce
        if len(node.args) != 2:
            raise PoetError('preduce() expects exactly 2 arguments',
                            node.line, node.col, 'semantic')
        at = self.type_check_expr(node.args[0], scope)
        lt = self.type_check_expr(node.args[1], scope)
        if at is None or at.kind != 'Func':
            raise PoetError(
                "preduce() expects a pure function name as its first argument",
                node.line, node.col, 'semantic')
        fname = at.element
        fn = self.functions.get(fname) if fname else None
        if fn is None:
            raise PoetError(f"preduce() function '{fname}' is undefined",
                            node.line, node.col, 'semantic')
        if not fn.pure:
            raise PoetError(
                f"function '{fname}' is not pure; preduce() runs it in "
                'parallel, so it must be pure',
                node.line, node.col, 'semantic')
        if len(fn.params) != 2:
            raise PoetError(
                f"preduce() function '{fname}' must take exactly 2 "
                f'arguments (got {len(fn.params)})',
                node.line, node.col, 'semantic')
        if lt.kind != 'List':
            raise PoetError(f'preduce() expects a list (got {lt})',
                            node.line, node.col, 'semantic')
        elem = lt.element if lt.element is not None else ANY
        self._preduce_kernel_fns.add(fname)
        self._defer_kernel(node, fname, lt)
        # both params pin from the list so the body type-checks (the
        # same-type fast path). If the body turns out to be a MIXED
        # reducer, the body check is retried with the accumulator param
        # unpinned - its type is the kernel's return or an annotation.
        for k in (0, 1):
            if k < len(fn.param_types) and fn.param_types[k] is not None \
                    and fn.param_types[k].kind == 'Any':
                fn.param_types[k] = elem
                fn._pmap_pinned = True
        return fn.return_ty if fn.return_ty is not None else ANY

    def _member_base_is_kernel(self, obj):
        """True when a Member's base chain bottoms out at a top-level var
        initialized by pmap/preduce/spawn: its element type is only known
        after function inference, so field checks on it must be deferred."""
        while isinstance(obj, Index):
            obj = obj.base
        if isinstance(obj, Name) and obj.name in self.top_vars:
            decl = self.top_vars[obj.name]
            return isinstance(decl.value, Call) and \
                getattr(decl.value, 'func', '') in BUILTINS_THREADS
        return False

    def _member_base_deferrable(self, e):
        """True for `name[i].field` where name is a top-level dynamic list
        whose element is still Any: push/insert may refine it later, and
        top-level initializers are type-checked before statements run."""
        if not isinstance(e, Index) or not isinstance(e.base, Name):
            return False
        name = e.base.name
        if name not in self.top_vars or name in self.consts:
            return False
        decl = self.top_vars[name]
        if getattr(decl, 'static', False):
            return False
        bt = getattr(decl, '_ty', None)
        return bt is not None and bt.kind == 'List' and \
            (bt.element is None or bt.element.kind == 'Any')

    def _value_has_deferred_member(self, n):
        if isinstance(n, Node):
            if getattr(n, '_member_deferred', False):
                return True
            for v in vars(n).values():
                if isinstance(v, Node) and self._value_has_deferred_member(v):
                    return True
                if isinstance(v, list):
                    for item in v:
                        if isinstance(item, Node) and self._value_has_deferred_member(item):
                            return True
        return False

    def _recheck_deferred_members(self, top_scope):
        """Re-validate top-level initializers that touched a member of a
        push-refinable list: the push has run by now, so the element type
        is final and the field check is exact."""
        for vd in self._pending_member_inits:
            vt = self.type_check_expr(vd.value, top_scope)
            if vt is not None and vt.kind != 'Any':
                vd._ty = vt
                info = top_scope.lookup_var(vd.name)
                if info is not None:
                    info.ty = vt

    def _check_dynamic_target(self, name, what, node, scope):
        """Mutators work only on local dynamic lists."""
        if name in self.consts:
            raise PoetError(f'cannot {what} a const list {name!r}', node.line, node.col, 'semantic')
        top = self.top_vars.get(name)
        if top is not None and top.static:
            raise PoetError(f'cannot {what} a static (x!:) list {name!r}; it is fixed-size',
                            node.line, node.col, 'semantic')
        if self.current_fn is not None and \
                any(p.name == name for p in self.current_fn.params):
            raise PoetError(f'cannot {what} list parameter {name!r} '
                            '(parameters are a fixed-size view)', node.line, node.col, 'semantic')

    # -- constants --
    def _analyze_consts(self):
        graph = {}
        for node in self.consts.values():
            graph[node.name] = self._deps_of_expr(node.value)
        for node in self.top_vars.values():
            if node.value is not None:
                graph[node.name] = self._deps_of_expr(node.value)

        # cycle detection
        color = dict.fromkeys(graph, 0)
        cycles = []

        def dfs(n, path):
            color[n] = 1
            for dep in graph.get(n, ()):
                if dep == n:
                    cycles.append(path + [dep])
                elif dep in graph:
                    if color[dep] == 1:
                        cycles.append(path + [dep])
                    elif color[dep] == 0:
                        dfs(dep, path + [dep])
            color[n] = 2

        for name in graph:
            if color[name] == 0:
                dfs(name, [name])
        if cycles:
            cyc = cycles[0]
            raise PoetError('cyclic dependency: ' + ' -> '.join(cyc), None, None, None, 'semantic')

        # const consistency: transitive deps of a const must be consts
        for name, node in self.consts.items():
            for d in self._transitive_deps(name, graph):
                if d not in self.consts:
                    raise PoetError(f"const '{name}' depends on non-constant '{d}'",
                                    node.line, node.col, 'semantic')

        # topo order and evaluation
        state = {}
        order = []

        def visit(n):
            if n in state:
                return
            state[n] = 1
            for d in graph.get(n, ()):
                if d in self.consts:
                    visit(d)
            state[n] = 2
            order.append(n)

        for name in graph:
            visit(name)

        for name in order:
            if name not in self.consts:
                continue
            node = self.consts[name]
            value = self.eval_const(node.value, {}, 0)
            self.const_values[name] = value
            node._value = value
            node._cty = self.const_ty(value)

    def const_ty(self, value):
        if isinstance(value, bool):
            return BOOL
        if isinstance(value, int):
            return INT
        if isinstance(value, float):
            return FLOAT
        if isinstance(value, str):
            return STRING
        if isinstance(value, list):
            return Ty('List', self.const_ty(value[0]) if value else ANY)
        return ANY

    def _deps_of_expr(self, node):
        deps = set()
        self._walk_expr(node, deps)
        return deps

    def _walk_expr(self, node, deps):
        if isinstance(node, Name):
            deps.add(node.name)
        elif isinstance(node, Binary):
            self._walk_expr(node.left, deps); self._walk_expr(node.right, deps)
        elif isinstance(node, Unary):
            self._walk_expr(node.operand, deps)
        elif isinstance(node, Ternary):
            self._walk_expr(node.cond, deps); self._walk_expr(node.then, deps); self._walk_expr(node.else_, deps)
        elif isinstance(node, ListLit):
            for it in node.items:
                self._walk_expr(it, deps)
        elif isinstance(node, Call):
            for a in node.args:
                self._walk_expr(a, deps)

    def _transitive_deps(self, name, graph):
        seen = set()
        stack = list(graph.get(name, ()))
        while stack:
            d = stack.pop()
            if d in seen:
                continue
            seen.add(d)
            stack.extend(graph.get(d, ()))
        return seen

    # -- void values --
    #
    # A function with no return value may only be called as a statement. This
    # runs after the last inference pass: while bodies are checked the callee
    # is still Any, so `x: f();` used to survive type checking and then emit
    # `void x = f();` for clang to reject.

    def _check_void_values(self):
        self._void_stmts(self.program)

    def _void_stmts(self, statements):
        for stmt in statements:
            if isinstance(stmt, FuncDecl):
                self._void_stmts(stmt.body or [])
            elif isinstance(stmt, (VarDecl, ConstDecl)):
                self._void_value(stmt.value)
            elif isinstance(stmt, ExprStmt):
                # the statement itself is a value position, but a bare call may
                # legitimately be void; only its parts must be values
                self._void_parts(stmt.expr)
            elif isinstance(stmt, IfStmt):
                self._void_value(stmt.cond)
                self._void_stmts(stmt.then_block)
                self._void_stmts(stmt.else_block)
            elif isinstance(stmt, WhileStmt):
                self._void_value(stmt.cond)
                self._void_stmts(stmt.body)
            elif isinstance(stmt, ForStmt):
                self._void_parts(stmt.iterable)
                self._void_stmts(stmt.body)
            elif isinstance(stmt, SwitchStmt):
                self._void_value(stmt.subject)
                for _value, block in stmt.cases:
                    self._void_value(_value)
                    self._void_stmts(block)
            elif isinstance(stmt, ReturnStmt):
                self._void_parts(stmt.value)

    def _void_parts(self, node):
        """`node` is in statement position: its own type is not a value."""
        if node is None:
            return
        if isinstance(node, Call):
            for arg in node.args:
                self._void_value(arg)
        elif isinstance(node, Binary):
            self._void_value(node.right)
            self._void_parts(node.left)
        else:
            self._void_value(node)

    def _void_value(self, node):
        if node is None:
            return
        ty = getattr(node, '_ty', None)
        if ty is not None and ty.kind == 'Void':
            raise PoetError('this value returns nothing; a function with no return '
                            'value can only be called as a statement',
                            node.line, node.col, 'semantic')
        if isinstance(node, Node):
            for value in vars(node).values():
                if isinstance(value, Node):
                    self._void_value(value)
                elif isinstance(value, (list, tuple)):
                    for item in value:
                        if isinstance(item, Node):
                            self._void_value(item)

    # -- purity --
    def _check_purity(self):
        for fn in self.functions.values():
            if fn.pure:
                self._check_purity_function(fn)

    def _check_purity_function(self, fn):
        errors = []
        # a param or a body-local declaration shadows a top-level variable:
        # a Name bound to it is a local read, not an external one
        shadowed = {p.name for p in fn.params}

        def collect_locals(node):
            if isinstance(node, VarDecl):
                shadowed.add(node.name)
            elif isinstance(node, Node):
                for value in vars(node).values():
                    if isinstance(value, Node):
                        collect_locals(value)
                    elif isinstance(value, (list, tuple)):
                        for item in value:
                            if isinstance(item, Node):
                                collect_locals(item)

        for st in fn.node.body:
            collect_locals(st)

        def walk(node):
            if isinstance(node, Call):
                if node.func == 'log' or node.func in BUILTINS_MUTATORS \
                        or node.func in BUILTINS_THREADS:
                    errors.append(f'it calls the non-pure builtin {node.func}()')
                elif node.func not in BUILTINS_PURE:
                    fn2 = self.functions.get(node.func)
                    if fn2 is None:
                        errors.append(f'it calls the non-pure builtin {node.func}()')
                    elif not fn2.pure:
                        errors.append(f"it calls the non-pure function '{node.func}'")
                for a in node.args:
                    walk(a)
                return
            if isinstance(node, Name):
                if node.name in self.top_vars and node.name not in shadowed:
                    errors.append(f"it reads the non-constant variable '{node.name}'")
                return
            if isinstance(node, Binary):
                walk(node.left); walk(node.right)
            elif isinstance(node, Unary):
                walk(node.operand)
            elif isinstance(node, Ternary):
                walk(node.cond); walk(node.then); walk(node.else_)
            elif isinstance(node, ListLit):
                for it in node.items:
                    walk(it)
            elif isinstance(node, Index):
                # descend into the base: a global list read/written through
                # an index or field access is still an external access
                # (race hole, see bench/attack1b_write_shared.poet)
                walk(node.base)
                walk(node.index)
            elif isinstance(node, Member):
                walk(node.obj)
            elif isinstance(node, StructInit):
                for v in node.values:
                    walk(v)
            elif isinstance(node, InterpStr):
                for kind, part in node.parts:
                    if kind == 'expr':
                        walk(part)
            elif isinstance(node, ExprStmt):
                walk(node.expr)
            elif isinstance(node, ReturnStmt):
                walk(node.value)
            elif isinstance(node, VarDecl):
                if node.value is not None:
                    walk(node.value)
            elif isinstance(node, IfStmt):
                walk(node.cond)
                for st in node.then_block:
                    walk(st)
                for st in node.else_block:
                    walk(st)
            elif isinstance(node, ForStmt):
                walk(node.iterable)
                for st in node.body:
                    walk(st)
            elif isinstance(node, WhileStmt):
                walk(node.cond)
                for st in node.body:
                    walk(st)

        def ext_base(e):
            """Resolve an Index/Member chain down to its base identifier."""
            while isinstance(e, (Index, Member)):
                e = e.base if isinstance(e, Index) else e.obj
            return e if isinstance(e, Name) else None

        def check_external(stmt):
            if isinstance(stmt, Binary) and stmt.op == '::':
                base = ext_base(stmt.left)
                if base is not None:
                    if base.name in self.top_vars or base.name in self.consts:
                        errors.append(f"it assigns the external variable '{base.name}'")
                    return
                if isinstance(stmt.left, Name):
                    if stmt.left.name in self.top_vars or stmt.left.name in self.consts:
                        errors.append(f"it assigns the external variable '{stmt.left.name}'")
                    return
            if isinstance(stmt, VarDecl) and getattr(stmt, '_is_assign', False):
                if stmt.name in self.top_vars or stmt.name in self.consts:
                    errors.append(f"it assigns the external variable '{stmt.name}'")
                return
            if isinstance(stmt, IfStmt):
                for st in stmt.then_block:
                    check_external(st)
                for st in stmt.else_block:
                    check_external(st)
            elif isinstance(stmt, ForStmt):
                for st in stmt.body:
                    check_external(st)
            elif isinstance(stmt, WhileStmt):
                for st in stmt.body:
                    check_external(st)
            elif isinstance(stmt, ExprStmt):
                check_external(stmt.expr)

        for st in fn.node.body:
            walk(st)
            check_external(st)
        if errors:
            # an assignment error is the clearer diagnosis when the same
            # statement both reads and writes the external
            msg = next((e for e in errors if e.startswith('it assigns')), errors[0])
            raise PoetError(f"function '{fn.name}' is declared pure but {msg}",
                            fn.node.line, fn.node.col, 'semantic')

    # -- constant evaluation --
    def eval_const(self, node, env, depth):
        if depth > 500:
            raise PoetError('constant evaluation recursion limit exceeded', None, None, None, 'semantic')
        if isinstance(node, IntLit):
            return node.value
        if isinstance(node, FloatLit):
            return node.value
        if isinstance(node, StrLit):
            return node.value
        if isinstance(node, InterpStr):
            out = ''
            for kind, part in node.parts:
                if kind == 'lit':
                    out += part
                else:
                    v = self.eval_const(part, env, depth + 1)
                    out += str(v) if not isinstance(v, str) else v
            return out
        if isinstance(node, BoolLit):
            return node.value
        if isinstance(node, ListLit):
            vals = [self.eval_const(it, env, depth + 1) for it in node.items]
            for it, v in zip(node.items, vals):
                if isinstance(v, list):
                    raise PoetError('nested list literals are not supported',
                                    it.line, it.col, 'semantic')
            return vals
        if isinstance(node, Name):
            if node.name in self.const_values:
                return self.const_values[node.name]
            if node.name in env:
                return env[node.name]
            raise PoetError(f"'{node.name}' is not a constant", node.line, node.col, 'semantic')
        if isinstance(node, Unary):
            t = self.eval_const(node.operand, env, depth + 1)
            if node.op == '!':
                return not t
            if node.op == '-':
                return -t
            raise PoetError(f'unsupported unary operator {node.op}', node.line, node.col, 'semantic')
        if isinstance(node, Binary):
            l = self.eval_const(node.left, env, depth + 1)
            r = self.eval_const(node.right, env, depth + 1)
            op = node.op
            if op == '+':
                if isinstance(l, str) and isinstance(r, str):
                    return l + r
                return l + r
            if op == '-':
                return l - r
            if op == '*':
                return l * r
            if op == '/':
                if r == 0:
                    raise PoetError('division by zero in constant', node.line, node.col, 'semantic')
                if isinstance(l, int) and isinstance(r, int):
                    return l // r
                return l / r
            if op == '%':
                return l % r
            if op == '==':
                return l == r
            if op == '!=':
                return l != r
            if op == '<':
                return l < r
            if op == '<=':
                return l <= r
            if op == '>':
                return l > r
            if op == '>=':
                return l >= r
            if op == '&&':
                return bool(l and r)
            if op == '||':
                return bool(l or r)
            if op == '::':
                raise PoetError('assignment is not allowed in a constant expression',
                                node.line, node.col, 'semantic')
            raise PoetError(f'unsupported binary operator {op}', node.line, node.col, 'semantic')
        if isinstance(node, Ternary):
            if self.eval_const(node.cond, env, depth + 1):
                return self.eval_const(node.then, env, depth + 1)
            return self.eval_const(node.else_, env, depth + 1)
        if isinstance(node, Call):
            if node.func == 'len':
                arg = self.eval_const(node.args[0], env, depth + 1)
                if isinstance(arg, list):
                    return len(arg)
                if isinstance(arg, str):
                    return len(arg)
                raise PoetError('len() expects a list or string', node.line, node.col, 'semantic')
            if node.func == 'range':
                raise PoetError('range() is only valid as a for-in iterable', node.line, node.col, 'semantic')
            if node.func == 'log':
                raise PoetError('log() cannot appear in a constant', node.line, node.col, 'semantic')
            if node.func in BUILTINS_MUTATORS or node.func in BUILTINS_THREADS:
                raise PoetError(f'{node.func}() cannot appear in a constant',
                                node.line, node.col, 'semantic')
            if node.func == 'str':
                v = self.eval_const(node.args[0], env, depth + 1)
                if isinstance(v, bool):
                    return 'true' if v else 'false'
                if isinstance(v, float):
                    s = str(v)
                    return s if ('.' in s or 'e' in s or 'E' in s) else s + '.0'
                return str(v)
            fn = self.functions.get(node.func)
            if fn is None:
                raise PoetError(f"function '{node.func}' is undefined", node.line, node.col, 'semantic')
            if not fn.pure:
                raise PoetError(f"function '{node.func}' is not pure; it cannot be called in a constant",
                                node.line, node.col, 'semantic')
            values = [self.eval_const(a, env, depth + 1) for a in node.args]
            return self._eval_function(fn, values, depth + 1)
        raise PoetError(f'cannot evaluate {type(node).__name__} in a constant',
                        node.line, node.col, 'semantic')

    def _eval_function(self, fn, arg_values, depth):
        env = {}
        for p, v in zip(fn.params, arg_values):
            env[p.name] = v
        last_value = None
        for st in fn.node.body:
            if isinstance(st, ReturnStmt):
                return self.eval_const(st.value, env, depth + 1)
            v = self._eval_const_stmt(st, env, depth + 1)
            if isinstance(st, ExprStmt) and v is not MISSING:
                last_value = v
        return last_value

    def _eval_const_stmt(self, stmt, env, depth):
        if isinstance(stmt, VarDecl):
            if stmt.value is None:
                return MISSING
            v = self.eval_const(stmt.value, env, depth + 1)
            env[stmt.name] = v
            return v
        if isinstance(stmt, ExprStmt):
            return self.eval_const(stmt.expr, env, depth + 1)
        if isinstance(stmt, ReturnStmt):
            return self.eval_const(stmt.value, env, depth + 1)
        if isinstance(stmt, IfStmt):
            block = stmt.then_block if self.eval_const(stmt.cond, env, depth + 1) else stmt.else_block
            for st in block:
                self._eval_const_stmt(st, env, depth + 1)
            return MISSING
        if isinstance(stmt, WhileStmt):
            iters = 0
            while self.eval_const(stmt.cond, env, depth + 1):
                for st in stmt.body:
                    self._eval_const_stmt(st, env, depth + 1)
                iters += 1
                if iters > 100000:
                    raise PoetError('constant loop limit exceeded', None, None, None, 'semantic')
            return MISSING
        if isinstance(stmt, ForStmt):
            it = stmt.iterable
            if isinstance(it, Call) and it.func == 'range':
                start = self.eval_const(it.args[0], env, depth + 1)
                end = self.eval_const(it.args[1], env, depth + 1)
                for i in range(start, end):
                    env[stmt.var] = i
                    for st in stmt.body:
                        self._eval_const_stmt(st, env, depth + 1)
                return MISSING
            items = self.eval_const(stmt.iterable, env, depth + 1)
            if not isinstance(items, list):
                raise PoetError('for-in iterable must be a list', stmt.line, stmt.col, 'semantic')
            for item in items:
                env[stmt.var] = item
                for st in stmt.body:
                    self._eval_const_stmt(st, env, depth + 1)
            return MISSING
        raise PoetError(f'cannot evaluate {type(stmt).__name__} in a constant',
                        stmt.line, stmt.col, 'semantic')


def _read_text(fh):
    data = fh.read()
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return data.decode('cp1252', errors='replace')


# ---------------------------------------------------------------------------
# codegen
# ---------------------------------------------------------------------------

C_RUNTIME = r'''#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

/* the scratch pool is thread-local: spawned tasks get their own pool, so
   string temporaries are built without any locking. The pool grows in
   malloc'd blocks (no fixed cap), so strings of any size work; it is
   reclaimed by poet_str_reset(), which runs at poet_reset(), at task
   end, and after every pool task. */
#ifdef _WIN32
#define POET_TLS __declspec(thread)
#else
#define POET_TLS __thread
#endif

typedef struct poet_str_block_s { struct poet_str_block_s* next; size_t cap, used; } poet_str_block;
static POET_TLS poet_str_block* poet_str_head = NULL;
static POET_TLS size_t poet_str_next_cap = 1u << 16;

static char* poet_pool_alloc(size_t n) {
    n += 1;
    if (poet_str_head == NULL || poet_str_head->used + n > poet_str_head->cap) {
        size_t hdr = (sizeof(poet_str_block) + 15u) & ~(size_t)15u;
        size_t cap = poet_str_next_cap;
        if (cap < (1u << 20)) {
            poet_str_next_cap = cap * 2;
        }
        if (n + hdr > cap) {
            cap = n + hdr;
        }
        poet_str_block* b = (poet_str_block*)malloc(hdr + cap);
        if (b == NULL) {
            fprintf(stderr, "runtime error: out of memory\n");
            exit(1);
        }
        b->next = poet_str_head;
        b->cap = cap;
        b->used = 0;
        poet_str_head = b;
    }
    char* dst = (char*)poet_str_head + ((sizeof(poet_str_block) + 15u) & ~(size_t)15u)
                + poet_str_head->used;
    poet_str_head->used += n;
    return dst;
}

/* reclaim this thread's string scratch; only safe when no surviving
   string points into it (poet_reset, task end, after a pool task) */
static void poet_str_reset(void) {
    poet_str_block* b = poet_str_head;
    while (b != NULL) {
        poet_str_block* next = b->next;
        free(b);
        b = next;
    }
    poet_str_head = NULL;
    poet_str_next_cap = 1u << 16;
}

static int poet_str_pool_blocks(void) {
    int n = 0;
    for (poet_str_block* b = poet_str_head; b != NULL; b = b->next) {
        ++n;
    }
    return n;
}

static char* poet_pool_write(const char* a, const char* b) {
    size_t la = strlen(a), lb = strlen(b);
    char* dst = poet_pool_alloc(la + lb);
    memcpy(dst, a, la);
    memcpy(dst + la, b, lb);
    dst[la + lb] = 0;
    return dst;
}

/* Result: value-or-error (no exceptions; checked by unwrap) */
typedef struct { int ok; __int128 value; const char* err; } poet_res;

static poet_res poet_ok(__int128 v) {
    poet_res r; r.ok = 1; r.value = v; r.err = ""; return r;
}
static poet_res poet_fail(const char* msg) {
    poet_res r; r.ok = 0; r.value = 0; r.err = msg; return r;
}
static int poet_res_is_ok(poet_res r) { return r.ok; }
static const char* poet_res_err(poet_res r) { return r.err; }
static __int128 poet_res_unwrap(poet_res r) {
    if (!r.ok) {
        fprintf(stderr, "runtime error: unwrap of a failed result: %s\n", r.err);
        exit(1);
    }
    return r.value;
}

/* dynamic list header: len, capacity, data pointer */
typedef struct { long long len; long long cap; __int128* data; } poet_li;
typedef struct { long long len; long long cap; double* data; } poet_lf;
typedef struct { long long len; long long cap; const char** data; } poet_ls;

/* ---- arena: every Poet heap allocation lives in bump blocks ----
   Nothing is freed during a run (the no-free contract is unchanged).
   Spawned tasks get a per-task arena (poet_task_arena) that is reclaimed
   when the task ends, so loops that spawn tasks do not grow memory.
   poet_reset() reclaims the global arena at once; a long-lived host calls
   it between poet_run() invocations for flat memory. */
typedef struct poet_block_s { struct poet_block_s* next; size_t cap, used; } poet_block;
typedef struct poet_arena_s { poet_block* head; } poet_arena_s;
static poet_arena_s poet_global_arena = { 0 };
static POET_TLS poet_arena_s* poet_task_arena = NULL;

static void* poet_arena_alloc(poet_arena_s* a, size_t n) {
    n = (n + 15u) & ~(size_t)15u;
    if (a->head == NULL || a->head->used + n > a->head->cap) {
        size_t hdr = (sizeof(poet_block) + 15u) & ~(size_t)15u;
        size_t cap = 1u << 20;   /* 1 MB blocks */
        if (n + hdr > cap) {
            cap = n + hdr;
        }
        poet_block* b = (poet_block*)malloc(hdr + cap);
        if (b == NULL) {
            fprintf(stderr, "runtime error: out of memory\n");
            exit(1);
        }
        b->next = a->head;
        b->cap = cap;
        b->used = 0;
        a->head = b;
    }
    void* p = (void*)((char*)a->head + ((sizeof(poet_block) + 15u) & ~(size_t)15u)
                      + a->head->used);
    a->head->used += n;
    return p;
}

static void poet_arena_free(poet_arena_s* a) {
    poet_block* b = a->head;
    while (b != NULL) {
        poet_block* next = b->next;
        free(b);
        b = next;
    }
    a->head = NULL;
}

static void* poet_amalloc(size_t n) {
    return poet_arena_alloc(poet_task_arena ? poet_task_arena : &poet_global_arena, n);
}

/* the global arena is written from many threads at once (parallel string
   kernels copy their results into it), so its bump allocation must be
   serialized. Task arenas are thread-local and stay lock-free;
   POET_NO_THREADS builds are single-threaded and skip the lock. */
#ifndef POET_NO_THREADS
#if defined(_WIN32)
#include <windows.h>
static SRWLOCK poet_glock = SRWLOCK_INIT;
#else
#include <pthread.h>
static pthread_mutex_t poet_glock = PTHREAD_MUTEX_INITIALIZER;
#endif
#endif

/* caller-lifetime allocation: always the global arena, even when called
   from inside a task (whose arena dies with the task) */
static void* poet_galloc(size_t n) {
#ifndef POET_NO_THREADS
#if defined(_WIN32)
    AcquireSRWLockExclusive(&poet_glock);
    void* p = poet_arena_alloc(&poet_global_arena, n);
    ReleaseSRWLockExclusive(&poet_glock);
#else
    pthread_mutex_lock(&poet_glock);
    void* p = poet_arena_alloc(&poet_global_arena, n);
    pthread_mutex_unlock(&poet_glock);
#endif
    return p;
#else
    return poet_arena_alloc(&poet_global_arena, n);
#endif
}

/* copy a string into caller-lifetime memory (kernel results, task rets) */
static const char* poet_gcopy_str(const char* s) {
    size_t n = strlen(s);
    char* d = (char*)poet_galloc(n + 1);
    memcpy(d, s, n + 1);
    return d;
}

/* arena realloc: copy to a fresh bump; the old bytes are reclaimed at
   the next reset (or task end), which is the arena contract */
static void* poet_agrow(void* p, size_t old_n, size_t new_n) {
    void* q = poet_amalloc(new_n);
    if (p != NULL) {
        memcpy(q, p, old_n < new_n ? old_n : new_n);
    }
    return q;
}

/* live global-arena blocks (task arenas are transient and not counted) */
static int poet_arena_blocks(void) {
    int n = 0;
    for (poet_block* b = poet_global_arena.head; b != NULL; b = b->next) {
        ++n;
    }
    return n;
}

/* reclaim the global arena; call between poet_run() invocations */
static void poet_reset(void) {
    poet_arena_free(&poet_global_arena);
    poet_str_reset();
}

static void* poet_xmalloc(size_t n) {
    return poet_amalloc(n);
}

static char* poet_str_concat(const char* a, const char* b) {
    return poet_pool_write(a, b);
}

/* portable 128-bit <-> double conversions (no libgcc dependency) */
static inline double poet_i2f(__int128 v) {
    unsigned __int128 u = v < 0 ? (unsigned __int128)(-v) : (unsigned __int128)v;
    double d = (double)(unsigned long long)(u >> 64) * 18446744073709551616.0 +
               (double)(unsigned long long)u;
    return v < 0 ? -d : d;
}

static inline __int128 poet_f2i(double d) {
    if (!(d == d)) {
        return (__int128)0;
    }
    if (d < 0) {
        return -poet_f2i(-d);
    }
    if (d >= 18446744073709551616.0 * 18446744073709551616.0) {
        return (__int128)0 - 1;
    }
    unsigned long long h = (unsigned long long)(d / 18446744073709551616.0);
    unsigned long long l =
        (unsigned long long)(d - (double)h * 18446744073709551616.0);
    return ((__int128)h << 64) | (__int128)l;
}

/* libgcc-compat shims: clang emits __floattidf/__fixdfti calls for
 * implicit 128-bit <-> double conversions; MSVC/UCRT ships neither.
 * On gcc/linux the libgcc member is only pulled when still undefined,
 * so a local definition never conflicts. */
double __floattidf(__int128 v) {
    return poet_i2f(v);
}

__int128 __fixdfti(double d) {
    return poet_f2i(d);
}

double __floatuntidf(unsigned __int128 v) {
    return (double)(unsigned long long)(v >> 64) * 18446744073709551616.0 +
           (double)(unsigned long long)v;
}

unsigned __int128 __fixunsdfti(double d) {
    if (!(d == d) || d <= 0.0) {
        return (unsigned __int128)0;
    }
    if (d >= 18446744073709551616.0 * 18446744073709551616.0) {
        return (unsigned __int128)0 - 1;
    }
    unsigned long long h = (unsigned long long)(d / 18446744073709551616.0);
    unsigned long long l =
        (unsigned long long)(d - (double)h * 18446744073709551616.0);
    return ((unsigned __int128)h << 64) | (unsigned __int128)l;
}


static int poet_u128_shr1(unsigned __int128* v) {
    int lo = (int)(*v & 1);
    *v >>= 1;
    return lo;
}

static __int128 poet_div_ll(__int128 a, __int128 b) {
    if (b == 0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    if (a >= -9223372036854775807LL - 1 && a <= 9223372036854775807LL &&
        b >= -9223372036854775807LL - 1 && b <= 9223372036854775807LL) {
        return (long long)a / (long long)b;
    }
    /* restoring division on unsigned 128-bit */
    unsigned __int128 ua = a < 0 ? (unsigned __int128)(-(a + 1)) + 1 : (unsigned __int128)a;
    unsigned __int128 ub = b < 0 ? (unsigned __int128)(-(b + 1)) + 1 : (unsigned __int128)b;
    int neg = (a < 0) != (b < 0);
    unsigned __int128 q = 0, r = 0;
    for (int i = 127; i >= 0; i--) {
        r <<= 1;
        r |= (ua >> i) & 1;
        if (r >= ub) {
            r -= ub;
            q |= (unsigned __int128)1 << i;
        }
    }
    if (neg) {
        q = (unsigned __int128)(q - 1) ; /* two's complement negate */
        q = ~q + 1;
    }
    return (__int128)q;
}

static __int128 poet_mod_ll(__int128 a, __int128 b) {
    if (b == 0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    if (a >= -9223372036854775807LL - 1 && a <= 9223372036854775807LL &&
        b >= -9223372036854775807LL - 1 && b <= 9223372036854775807LL) {
        return (long long)a % (long long)b;
    }
    unsigned __int128 ua = a < 0 ? (unsigned __int128)(-(a + 1)) + 1 : (unsigned __int128)a;
    unsigned __int128 ub = b < 0 ? (unsigned __int128)(-(b + 1)) + 1 : (unsigned __int128)b;
    unsigned __int128 q = 0, r = 0;
    for (int i = 127; i >= 0; i--) {
        r <<= 1;
        r |= (ua >> i) & 1;
        if (r >= ub) {
            r -= ub;
            q |= (unsigned __int128)1 << i;
        }
    }
    if (a < 0 && r != 0) {
        r = ub - r;
    }
    return (__int128)r;
}

static double poet_div_f(double a, double b) {
    if (b == 0.0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    return a / b;
}

/* ---- math builtins (pure; usable inside parallel kernels) ---- */
static __int128 poet_abs_i(__int128 a) { return a < 0 ? -a : a; }
static double poet_abs_f(double a) { return fabs(a); }
static double poet_sqrt_f(double a) { return sqrt(a); }
static double poet_exp_f(double a) { return exp(a); }
static double poet_ln_f(double a) { return log(a); }
static double poet_pow_f(double a, double b) { return pow(a, b); }
static double poet_floor_f(double a) { return floor(a); }
static double poet_ceil_f(double a) { return ceil(a); }
static double poet_round_f(double a) { return round(a); }
static __int128 poet_min_i(__int128 a, __int128 b) { return a < b ? a : b; }
static __int128 poet_max_i(__int128 a, __int128 b) { return a > b ? a : b; }
static double poet_min_f(double a, double b) { return a < b ? a : b; }
static double poet_max_f(double a, double b) { return a > b ? a : b; }

static __int128 poet_at(const __int128* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static __int128* poet_at_ref(const __int128* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (__int128*)&a[i];
}

static double poet_at_f(const double* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static double* poet_at_ref_f(const double* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (double*)&a[i];
}

static const char* poet_at_s(const char* const* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static const char** poet_at_ref_s(const char* const* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (const char**)&a[i];
}

/* bounds-checked index for struct-element lists, whose storage is a plain
   C array of the struct type (no per-type poet_at variant exists) */
static long long poet_checked_idx(long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return i;
}

/* --- dynamic lists --- */
static void poet_dyn_oob(long long i, long long n) {
    fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
    exit(1);
}

static void poet_ensure_cap_i(poet_li* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(__int128), (size_t)cap * sizeof(__int128));
    l->cap = cap;
}
static void poet_push_i(poet_li* l, __int128 v) {
    poet_ensure_cap_i(l, l->len + 1);
    l->data[l->len++] = v;
}
static __int128 poet_pop_i(poet_li* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_i(poet_li* l, long long i, __int128 v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_i(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(__int128));
    l->data[i] = v;
    l->len++;
}
static __int128 poet_remove_i(poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    __int128 v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(__int128));
    l->len--;
    return v;
}
static __int128 poet_dyn_set_i(poet_li* l, long long i, __int128 v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static __int128* poet_dyn_at_i(poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static __int128 poet_dyn_get_i(const poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_li poet_copy_i(const poet_li* src) {
    poet_li d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(__int128));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(__int128));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_li poet_gcopy_i(const poet_li* src) {
    poet_li d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(__int128));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(__int128));
    return d;
}

static void poet_ensure_cap_f(poet_lf* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(double), (size_t)cap * sizeof(double));
    l->cap = cap;
}
static void poet_push_f(poet_lf* l, double v) {
    poet_ensure_cap_f(l, l->len + 1);
    l->data[l->len++] = v;
}
static double poet_pop_f(poet_lf* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_f(poet_lf* l, long long i, double v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_f(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(double));
    l->data[i] = v;
    l->len++;
}
static double poet_remove_f(poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    double v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(double));
    l->len--;
    return v;
}
static double poet_dyn_set_f(poet_lf* l, long long i, double v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static double* poet_dyn_at_f(poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static double poet_dyn_get_f(const poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_lf poet_copy_f(const poet_lf* src) {
    poet_lf d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(double));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(double));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_lf poet_gcopy_f(const poet_lf* src) {
    poet_lf d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(double));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(double));
    return d;
}

static void poet_ensure_cap_s(poet_ls* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(char*), (size_t)cap * sizeof(char*));
    l->cap = cap;
}
static void poet_push_s(poet_ls* l, const char* v) {
    poet_ensure_cap_s(l, l->len + 1);
    l->data[l->len++] = v;
}
static const char* poet_pop_s(poet_ls* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_s(poet_ls* l, long long i, const char* v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_s(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(char*));
    l->data[i] = v;
    l->len++;
}
static const char* poet_remove_s(poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    const char* v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(char*));
    l->len--;
    return v;
}
static const char* poet_dyn_set_s(poet_ls* l, long long i, const char* v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static const char** poet_dyn_at_s(poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static const char* poet_dyn_get_s(const poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_ls poet_copy_s(const poet_ls* src) {
    poet_ls d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(char*));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(char*));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_ls poet_gcopy_s(const poet_ls* src) {
    poet_ls d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(char*));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(char*));
    return d;
}

static int poet_str_cmp(const char* a, const char* b) { return strcmp(a, b); }

static long long poet_str_len(const char* s) { return (long long)strlen(s); }

static long long poet_str_find(const char* hay, const char* needle) {
    const char* p = strstr(hay, needle);
    return p ? (long long)(p - hay) : -1LL;
}

static const char* poet_str_slice(const char* s, long long start, long long end) {
    long long n = (long long)strlen(s);
    if (start < 0) start = 0;
    if (end > n) end = n;
    if (start > end) { start = end; }
    char* dst = poet_pool_alloc((size_t)(end - start));
    memcpy(dst, s + start, (size_t)(end - start));
    dst[end - start] = 0;
    return dst;
}

static void poet_log_int(long long v) { printf("%lld\n", v); }

static char* poet_str_from_i128(__int128 v) {
    char tmp[48];
    int pos = 0;
    unsigned __int128 u;
    size_t need = 1;
    if (v < 0) {
        need += 1;
        u = (unsigned __int128)(-(v + 1)) + 1;
    } else {
        u = (unsigned __int128)v;
    }
    if (u == 0) {
        tmp[pos++] = '0';
    }
    while (u > 0) {
        tmp[pos++] = (char)('0' + (int)(u % 10));
        u /= 10;
    }
    need += (size_t)pos;
    size_t w = 0;
    char* dst = poet_pool_alloc(need);
    if (v < 0) {
        dst[w++] = '-';
    }
    while (pos > 0) {
        dst[w++] = tmp[--pos];
    }
    dst[w] = 0;
    return dst;
}

static char* poet_str_from_float(double v) {
    char buf[40];
    snprintf(buf, 40, "%g", v);
    size_t n = strlen(buf);
    char* dst = poet_pool_alloc(n);
    memcpy(dst, buf, n + 1);
    return dst;
}

static char* poet_str_from_bool(int v) {
    char* dst = poet_pool_alloc(5);
    if (v) {
        memcpy(dst, "true", 5);
    } else {
        memcpy(dst, "false", 6);
    }
    return dst;
}

static void poet_log_i128(__int128 v) {
    char buf[48];
    int pos = 0;
    unsigned __int128 u;
    if (v < 0) {
        putchar('-');
        u = (unsigned __int128)(-(v + 1)) + 1;
    } else {
        u = (unsigned __int128)v;
    }
    if (u == 0) {
        putchar('0');
    }
    while (u > 0) {
        buf[pos++] = (char)('0' + (int)(u % 10));
        u /= 10;
    }
    while (pos > 0) {
        putchar(buf[--pos]);
    }
    putchar('\n');
}
static void poet_log_float(double v) { printf("%g\n", v); }
static void poet_log_bool(int v) { printf("%s\n", v ? "true" : "false"); }
static void poet_log_str(const char* v) { printf("%s\n", v); }

/* Kernel slicing applies to both builds: POET_NO_THREADS drains the same
   batch on the calling thread instead of the worker pool. */
#define POET_POOL_SIZE 16
#define POET_BATCH_SLICES (POET_POOL_SIZE * 4)

/* ---- concurrency: spawn/join (isolated tasks) and pmap/preduce (pure
   parallel kernels). Tasks receive deep copies and cannot read globals,
   so they cannot race; the scratch pool is thread-local. ---- */
#ifndef POET_NO_THREADS
#if defined(_WIN32)
#include <windows.h>
typedef HANDLE poet_thread_t;
#else
#include <pthread.h>
typedef pthread_t poet_thread_t;
#endif

typedef struct {
    poet_thread_t t;
    int joined;
    int has_ret;
    int is_list;
    __int128 ri;
    double rf;
    const char* rs;
    void* rl;
} poet_h;

typedef struct { void (*fn)(void*); void* arg; } poet_task;

#if defined(_WIN32)
static DWORD WINAPI poet_task_tramp(LPVOID p) {
#else
static void* poet_task_tramp(void* p) {
#endif
    poet_task t = *(poet_task*)p;
    poet_arena_s local = { 0 };
    poet_task_arena = &local;   /* task body allocations die with the task */
    t.fn(t.arg);
    poet_task_arena = NULL;
    poet_arena_free(&local);
    poet_str_reset();   /* the task's scratch dies with the task */
#if defined(_WIN32)
    return 0;
#else
    return NULL;
#endif
}

static poet_h* poet_spawn_run(poet_h* h, void (*fn)(void*), void* arg) {
    memset(h, 0, sizeof(*h));
    poet_task* tp = (poet_task*)poet_xmalloc(sizeof(poet_task));
    tp->fn = fn;
    tp->arg = arg;
#if defined(_WIN32)
    h->t = CreateThread(NULL, 0, poet_task_tramp, tp, 0, NULL);
    if (h->t == NULL) {
        fprintf(stderr, "runtime error: spawn failed\n");
        exit(1);
    }
#else
    if (pthread_create(&h->t, NULL, poet_task_tramp, tp) != 0) {
        fprintf(stderr, "runtime error: spawn failed\n");
        exit(1);
    }
#endif
    return h;
}

static void poet_join_common(poet_h* h) {
    if (h->joined) {
        return;
    }
#if defined(_WIN32)
    WaitForSingleObject(h->t, INFINITE);
    CloseHandle(h->t);
#else
    pthread_join(h->t, NULL);
#endif
    h->joined = 1;
}

static void poet_join_v(poet_h* h) { poet_join_common(h); }
static __int128 poet_join_i(poet_h* h) { poet_join_common(h); return h->ri; }
static double poet_join_f(poet_h* h) { poet_join_common(h); return h->rf; }
static int poet_join_b(poet_h* h) { poet_join_common(h); return (int)h->ri; }
/* a string result was built in the task's thread-local pool, which dies
   with the task's thread: copy it into this thread's pool */
static const char* poet_join_s(poet_h* h) {
    poet_join_common(h);
    size_t n = strlen(h->rs);
    char* dst = poet_pool_alloc(n);
    memcpy(dst, h->rs, n + 1);
    return dst;
}
static void* poet_join_l(poet_h* h) { poet_join_common(h); return h->rl; }

static void poet_store_ret_i(poet_h* h, __int128 v) { h->ri = v; h->has_ret = 1; }
static void poet_store_ret_f(poet_h* h, double v) { h->rf = v; h->has_ret = 1; }
static void poet_store_ret_b(poet_h* h, int v) { h->ri = (__int128)v; h->has_ret = 1; }
static void poet_store_ret_s(poet_h* h, const char* v) {
    /* the task thread's TLS scratch dies with the thread: copy to
       caller-lifetime memory */
    size_t n = strlen(v);
    char* dst = (char*)poet_galloc(n + 1);
    memcpy(dst, v, n + 1);
    h->rs = dst;
    h->has_ret = 1;
}
static void poet_store_ret_l(poet_h* h, void* header, size_t size, size_t elem_size) {
    /* the task's arena dies with the task: copy header AND data into
       caller-lifetime (global) memory */
    poet_li* src = (poet_li*)header;
    poet_li* dst = (poet_li*)poet_galloc(size);
    memcpy(dst, src, size);
    dst->data = poet_galloc((size_t)src->len * elem_size);
    memcpy(dst->data, src->data, (size_t)src->len * elem_size);
    h->rl = dst;
    h->is_list = 1;
}

static void poet_store_ret_ls(poet_h* h, poet_ls* src) {
    /* string elements live in the task's scratch: copy each one into
       caller-lifetime memory */
    poet_ls* dst = (poet_ls*)poet_galloc(sizeof(poet_ls));
    dst->len = src->len;
    dst->cap = src->len > 0 ? src->len : 4;
    dst->data = (const char**)poet_galloc((size_t)dst->cap * sizeof(const char*));
    for (long long i = 0; i < src->len; ++i) {
        dst->data[i] = poet_gcopy_str(src->data[i]);
    }
    h->rl = dst;
    h->is_list = 1;
}

static void* poet_galloc_and_copy(const void* src, size_t size) {
    void* dst = poet_galloc(size);
    memcpy(dst, src, size);
    return dst;
}

static void* poet_spawn_copy_args(void* src, size_t size) {
    return poet_galloc_and_copy(src, size);
}

/* ---- persistent worker pool for short parallel kernels ----
   POET_POOL_SIZE workers are started lazily on the first kernel call and
   reused for every later call, so pmap/pfilter/preduce never pay thread
   creation again. Each worker owns a two-event mailbox: the caller posts
   one task and waits for that worker's done event. No shared queue: the
   kernels split into G disjoint slices, one per worker. */

#define POET_BATCH_TASK ((poet_pool_task*)1)   /* sentinel: "pull from the batch" */

/* shared batch state for the current oversubscribed run */
static void (*poet_batch_fn)(void*) = 0;
static void** poet_batch_args = 0;
static long poet_batch_n = 0;
#if defined(_WIN32)
static volatile long poet_batch_next = 0;
#else
static long poet_batch_next = 0;
#endif

#if defined(_WIN32)
static long poet_batch_claim(void) {
    return InterlockedIncrement((volatile LONG*)&poet_batch_next) - 1;
}
#else
static long poet_batch_claim(void) {
    return __atomic_fetch_add(&poet_batch_next, 1, __ATOMIC_RELAXED);
}
#endif

typedef struct {
    void (*fn)(void*);
    void* arg;
    volatile long done;
} poet_pool_task;

typedef struct {
#if defined(_WIN32)
    HANDLE wake;          /* auto-reset: "run your task" */
    HANDLE done_ev;       /* auto-reset: "task finished" */
#else
    pthread_mutex_t mu;
    pthread_cond_t cv;
    int has_task;
    int done;
#endif
    poet_pool_task* task;
    poet_thread_t thread;
} poet_pool_worker;

static poet_pool_worker poet_pool[POET_POOL_SIZE];
static int poet_pool_up = 0;

#if defined(_WIN32)
static DWORD WINAPI poet_pool_worker_run(LPVOID p) {
#else
static void* poet_pool_worker_run(void* p) {
#endif
    poet_pool_worker* w = (poet_pool_worker*)p;
    for (;;) {
#if defined(_WIN32)
        WaitForSingleObject(w->wake, INFINITE);
#else
        pthread_mutex_lock(&w->mu);
        while (!w->has_task) {
            pthread_cond_wait(&w->cv, &w->mu);
        }
        pthread_mutex_unlock(&w->mu);
#endif
        poet_pool_task* t = w->task;
        w->task = NULL;
        if (t == POET_BATCH_TASK) {
            /* oversubscribed batch: claim and run slices until empty */
            for (;;) {
                long idx = poet_batch_claim();
                if (idx >= poet_batch_n) {
                    break;
                }
                poet_batch_fn(poet_batch_args[idx]);
            }
            poet_str_reset();   /* worker scratch held only temporaries */
#if defined(_WIN32)
            SetEvent(w->done_ev);
#else
            pthread_mutex_lock(&w->mu);
            w->done = 1;
            w->has_task = 0;
            pthread_cond_broadcast(&w->cv);
            pthread_mutex_unlock(&w->mu);
#endif
            continue;
        }
        if (t == NULL) {
            break;   /* NULL task: shut the worker down */
        }
        t->fn(t->arg);
        poet_str_reset();   /* worker scratch held only temporaries */
        t->done = 1;
#if defined(_WIN32)
        SetEvent(w->done_ev);
#else
        pthread_mutex_lock(&w->mu);
        w->done = 1;
        w->has_task = 0;
        pthread_cond_broadcast(&w->cv);
        pthread_mutex_unlock(&w->mu);
#endif
    }
    return 0;
}

static void poet_pool_init(void) {
    if (poet_pool_up) {
        return;
    }
    poet_pool_up = 1;
    for (int i = 0; i < POET_POOL_SIZE; ++i) {
        poet_pool_worker* w = &poet_pool[i];
        w->task = NULL;
#if defined(_WIN32)
        w->wake = CreateEvent(NULL, FALSE, FALSE, NULL);
        w->done_ev = CreateEvent(NULL, FALSE, FALSE, NULL);
        if (w->wake == NULL || w->done_ev == NULL) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#else
        pthread_mutex_init(&w->mu, NULL);
        pthread_cond_init(&w->cv, NULL);
        w->has_task = 0;
        w->done = 0;
#endif
#if defined(_WIN32)
        w->thread = CreateThread(NULL, 0, poet_pool_worker_run, w, 0, NULL);
        if (w->thread == NULL) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#else
        if (pthread_create(&w->thread, NULL, poet_pool_worker_run, w) != 0) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#endif
    }
}

/* post one task to worker k and block until it is done */
static void poet_pool_submit(int k, poet_pool_task* t) {
    poet_pool_worker* w = &poet_pool[k];
    w->task = t;
#if defined(_WIN32)
    SetEvent(w->wake);
    WaitForSingleObject(w->done_ev, INFINITE);
#else
    pthread_mutex_lock(&w->mu);
    w->done = 0;
    w->has_task = 1;
    pthread_cond_signal(&w->cv);
    pthread_mutex_unlock(&w->mu);
    pthread_mutex_lock(&w->mu);
    while (!w->done) {
        pthread_cond_wait(&w->cv, &w->mu);
    }
    w->has_task = 0;
    pthread_mutex_unlock(&w->mu);
#endif
}

/* post n tasks and wait for all of them. n may exceed the worker count:
   extra slices sit in a shared batch and every worker pulls the next
   unclaimed slice when it finishes. */
static void poet_pool_run_all(int n, void (*fn)(void*), void** args) {
    poet_pool_init();
    poet_pool_task tasks[POET_POOL_SIZE];
    if (n > POET_POOL_SIZE) {
        poet_batch_fn = fn;
        poet_batch_args = args;
        poet_batch_n = n;
        poet_batch_next = 0;
        for (int k = 0; k < POET_POOL_SIZE; ++k) {
            poet_pool_worker* w = &poet_pool[k];
            w->task = POET_BATCH_TASK;
#if defined(_WIN32)
            SetEvent(w->wake);
#else
            pthread_mutex_lock(&w->mu);
            w->done = 0;
            w->has_task = 1;
            pthread_cond_signal(&w->cv);
            pthread_mutex_unlock(&w->mu);
#endif
        }
        for (int k = 0; k < POET_POOL_SIZE; ++k) {
            poet_pool_worker* w = &poet_pool[k];
#if defined(_WIN32)
            WaitForSingleObject(w->done_ev, INFINITE);
#else
            pthread_mutex_lock(&w->mu);
            while (!w->done) {
                pthread_cond_wait(&w->cv, &w->mu);
            }
            w->has_task = 0;
            pthread_mutex_unlock(&w->mu);
#endif
        }
        return;
    }
    for (int k = 0; k < n; ++k) {
        tasks[k].fn = fn;
        tasks[k].arg = args[k];
        tasks[k].done = 0;
    }
    for (int k = 0; k < n; ++k) {
        poet_pool_worker* w = &poet_pool[k];
        w->task = &tasks[k];
#if defined(_WIN32)
        SetEvent(w->wake);
#else
        pthread_mutex_lock(&w->mu);
        w->done = 0;
        w->has_task = 1;
        pthread_cond_signal(&w->cv);
        pthread_mutex_unlock(&w->mu);
#endif
    }
    for (int k = 0; k < n; ++k) {
        poet_pool_worker* w = &poet_pool[k];
#if defined(_WIN32)
        WaitForSingleObject(w->done_ev, INFINITE);
#else
        pthread_mutex_lock(&w->mu);
        while (!w->done) {
            pthread_cond_wait(&w->cv, &w->mu);
        }
        w->has_task = 0;
        pthread_mutex_unlock(&w->mu);
#endif
    }
}

#else
/* POET_NO_THREADS: single-threaded fallback (WebAssembly and friends).
   spawn runs its task synchronously; kernels run every slice on the
   calling thread. Every helper keeps the threaded ABI, so generated
   code is identical for both builds. */
typedef struct {
    int joined;
    int has_ret;
    int is_list;
    __int128 ri;
    double rf;
    const char* rs;
    void* rl;
} poet_h;

static poet_h* poet_spawn_run(poet_h* h, void (*fn)(void*), void* arg) {
    memset(h, 0, sizeof(*h));
    fn(arg);   /* synchronous: the task runs to completion here */
    return h;
}

static void poet_join_common(poet_h* h) { (void)h; }
static void poet_join_v(poet_h* h) { poet_join_common(h); }
static __int128 poet_join_i(poet_h* h) { poet_join_common(h); return h->ri; }
static double poet_join_f(poet_h* h) { poet_join_common(h); return h->rf; }
static int poet_join_b(poet_h* h) { poet_join_common(h); return (int)h->ri; }
static const char* poet_join_s(poet_h* h) { poet_join_common(h); return h->rs; }
static void* poet_join_l(poet_h* h) { poet_join_common(h); return h->rl; }

static void poet_store_ret_i(poet_h* h, __int128 v) { h->ri = v; h->has_ret = 1; }
static void poet_store_ret_f(poet_h* h, double v) { h->rf = v; h->has_ret = 1; }
static void poet_store_ret_b(poet_h* h, int v) { h->ri = (__int128)v; h->has_ret = 1; }
static void poet_store_ret_s(poet_h* h, const char* v) { h->rs = v; h->has_ret = 1; }
static void poet_store_ret_l(poet_h* h, void* header, size_t size, size_t elem_size) {
    /* the task ran on this thread: allocations already live in the
       global arena, only the stack-local header must be copied out */
    (void)elem_size;
    poet_li* dst = (poet_li*)poet_galloc(size);
    memcpy(dst, header, size);
    h->rl = dst;
    h->is_list = 1;
}
static void poet_store_ret_ls(poet_h* h, poet_ls* src) {
    poet_ls* dst = (poet_ls*)poet_galloc(sizeof(poet_ls));
    dst->len = src->len;
    dst->cap = src->len > 0 ? src->len : 4;
    dst->data = (const char**)poet_galloc((size_t)dst->cap * sizeof(const char*));
    for (long long i = 0; i < src->len; ++i) {
        dst->data[i] = src->data[i];   /* this thread's pool: strings stay valid */
    }
    h->rl = dst;
    h->is_list = 1;
}

static void* poet_spawn_copy_args(void* src, size_t size) {
    (void)size;
    return src;   /* no thread escape: the args live as long as the task */
}

static void poet_pool_run_all(int n, void (*fn)(void*), void** args) {
    for (int k = 0; k < n; ++k) {
        fn(args[k]);
        poet_str_reset();
    }
}
#endif   /* POET_NO_THREADS */

/* ---- pmap/preduce cell: one element job's input and result ---- */
typedef struct {
    void* list;          /* source list header (poet_l*) */
    long long index;     /* element index */
    void* out_list;      /* destination list header (result elem kind) */
    __int128 ri;
    double rf;
    const char* rs;
} poet_pm_cell;

/* pmap with an Int-returning pure function over an Int list */
typedef struct {
    const __int128* data;
    long long len;
    __int128* out;
    __int128 (*f)(__int128);
} poet_pmap_ii_args;

typedef struct {
    const __int128* data;
    __int128* out;
    long long start;
    long long len;
    __int128 (*f)(__int128);
} poet_pmap_ii_slice;

static void poet_pmap_ii_slice_run(void* p) {
    poet_pmap_ii_slice* s = (poet_pmap_ii_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}

static poet_li poet_pmap_ii(void (*unused)(void*), poet_li* src,
                            __int128 (*f)(__int128)) {
    (void)unused;
    poet_li out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = poet_xmalloc((size_t)out.cap * sizeof(__int128));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                           : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_ii_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = src->data;
        slices[k].out = out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_ii_slice_run, args);
    } else {
        poet_pmap_ii_slice_run(&slices[0]);
    }
    return out;
}

/* pfilter: keep elements where a pure Bool predicate holds.
   One worker thread per call; the result list is built by the worker and
   the header copied back. Generic over the element type via the macros
   below (element C type + dyn helpers come from the caller's suffix). */

typedef struct {
    void* data;
    void* out;
    long long len;
    long long* out_len;
    int (*tramp)(void*, long long);
    void* f;
    size_t elem_size;
} poet_pfilter_args;

static void poet_pfilter_run(void* p) {
    poet_pfilter_args* a = (poet_pfilter_args*)p;
    char* dst = (char*)a->out;
    const char* src = (const char*)a->data;
    long long kept = 0;
    for (long long i = 0; i < a->len; ++i) {
        if (a->tramp(a->f, (long long)(src + (size_t)i * a->elem_size))) {
            memcpy(dst + (size_t)kept * a->elem_size,
                   src + (size_t)i * a->elem_size, a->elem_size);
            ++kept;
        }
    }
    *a->out_len = kept;
}

typedef struct {
    void* data;
    void* out;
    long long start;
    long long len;
    long long kept;
    int (*tramp)(void*, long long);
    void* f;
    size_t elem_size;
} poet_pfilter_slice;

static void poet_pfilter_slice_run(void* p) {
    poet_pfilter_slice* s = (poet_pfilter_slice*)p;
    char* dst = (char*)s->out;
    const char* src = (const char*)s->data;
    long long kept = 0;
    for (long long i = 0; i < s->len; ++i) {
        if (s->tramp(s->f, (long long)(src + (size_t)(s->start + i) * s->elem_size))) {
            memcpy(dst + (size_t)(s->start + kept) * s->elem_size,
                   src + (size_t)(s->start + i) * s->elem_size, s->elem_size);
            ++kept;
        }
    }
    s->kept = kept;
}

static void* poet_pfilter_common(void* data, long long len, void* out,
                                 long long* out_len,
                                 int (*tramp)(void*, long long), void* f,
                                 size_t elem_size) {
    if (len < POET_POOL_SIZE * 2) {
        /* small list: the filter is cheaper than the pool round trip;
           run it inline on the caller's thread */
        poet_pfilter_slice one;
        one.data = data;
        one.out = out;
        one.start = 0;
        one.len = len;
        one.kept = 0;
        one.tramp = tramp;
        one.f = f;
        one.elem_size = elem_size;
        poet_pfilter_slice_run(&one);
        *out_len = one.kept;
        return out;
    }
    /* big list: G disjoint slices filtered in parallel on the pool, then
       the partial results are compacted in order (each slice wrote its
       kept elements at its own start offset, so no cross-slice races) */
    int g = POET_BATCH_SLICES;
    long long chunk = (len + g - 1) / g;
    poet_pfilter_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    int used = 0;
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long slen = len - start;
        if (slen > chunk) slen = chunk;
        if (slen <= 0) break;
        slices[used].data = data;
        slices[used].out = out;
        slices[used].start = start;
        slices[used].len = slen;
        slices[used].kept = 0;
        slices[used].tramp = tramp;
        slices[used].f = f;
        slices[used].elem_size = elem_size;
        args[used] = &slices[used];
        ++used;
    }
    poet_pool_run_all(used, poet_pfilter_slice_run, args);
    /* compact: slice k's kept elements sit at [start, start+kept) but the
       final list must be dense, so move each slice's block down to the
       running total (memmove handles overlap) */
    char* base = (char*)out;
    long long total = 0;
    for (int k = 0; k < used; ++k) {
        if (slices[k].kept == 0) continue;
        if (slices[k].start != total) {
            memmove(base + (size_t)total * elem_size,
                    base + (size_t)slices[k].start * elem_size,
                    (size_t)slices[k].kept * elem_size);
        }
        total += slices[k].kept;
    }
    *out_len = total;
    return out;
}

static int poet_pfilter_i_tramp(void* f, long long ep) {
    __int128 v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(__int128))f)(v);
}

static poet_li poet_pfilter_i(void (*unused)(void*), poet_li* src,
                              int (*f)(__int128)) {
    (void)unused;
    poet_li out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = poet_xmalloc((size_t)out.cap * sizeof(__int128));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_i_tramp, (void*)f, sizeof(__int128));
    return out;
}

static int poet_pfilter_f_tramp(void* f, long long ep) {
    double v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(double))f)(v);
}

static poet_lf poet_pfilter_f(void (*unused)(void*), poet_lf* src,
                              int (*f)(double)) {
    (void)unused;
    poet_lf out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (double*)poet_xmalloc((size_t)out.cap * sizeof(double));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_f_tramp, (void*)f, sizeof(double));
    return out;
}

static int poet_pfilter_s_tramp(void* f, long long ep) {
    const char* v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(const char*))f)(v);
}

static poet_ls poet_pfilter_s(void (*unused)(void*), poet_ls* src,
                              int (*f)(const char*)) {
    (void)unused;
    poet_ls out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (const char**)poet_xmalloc((size_t)out.cap * sizeof(const char*));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_s_tramp, (void*)f, sizeof(const char*));
    return out;
}

/* preduce with an Int-returning pure function over an Int list */
typedef struct {
    const __int128* data;
    long long start;
    long long len;
    __int128 (*f)(__int128, __int128);
    __int128 out;
} poet_preduce_ii_slice;

static void poet_preduce_ii_slice_run(void* p) {
    poet_preduce_ii_slice* s = (poet_preduce_ii_slice*)p;
    __int128 acc = s->data[s->start];
    for (long long i = 1; i < s->len; ++i) {
        acc = s->f(acc, s->data[s->start + i]);
    }
    s->out = acc;
}

static __int128 poet_preduce_ii(__int128 (*f)(__int128, __int128),
                                poet_li* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    if (src->len < POET_POOL_SIZE * 2) {
        /* small list: the fold is cheaper than the round trip */
        __int128 acc = src->data[0];
        for (long long i = 1; i < src->len; ++i) {
            acc = f(acc, src->data[i]);
        }
        return acc;
    }
    /* two-phase tree reduce: fold G disjoint slices in parallel, then
       combine the G partial results serially */
    int g = POET_BATCH_SLICES;
    long long chunk = (src->len + g - 1) / g;
    poet_preduce_ii_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        if (len <= 0) { g = k; break; }
        slices[k].data = src->data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    poet_pool_run_all(g, poet_preduce_ii_slice_run, args);
    __int128 acc = slices[0].out;
    for (int k = 1; k < g; ++k) {
        acc = f(acc, slices[k].out);
    }
    return acc;
}

/* ---- pmap/preduce kernels for Float and String element types ----
   Same shape as the ii pair: one worker thread per kernel call, deep-copied
   destination, pure function adapters supplied by the compiler. ---- */

typedef struct {
    const double* data;
    long long len;
    double* out;
    double (*f)(double);
} poet_pmap_ff_args;

typedef struct {
    const double* data;
    double* out;
    long long start;
    long long len;
    double (*f)(double);
} poet_pmap_ff_slice;

static void poet_pmap_ff_slice_run(void* p) {
    poet_pmap_ff_slice* s = (poet_pmap_ff_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}

static poet_lf poet_pmap_ff(void (*unused)(void*), poet_lf* src,
                            double (*f)(double)) {
    (void)unused;
    poet_lf out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (double*)poet_xmalloc((size_t)out.cap * sizeof(double));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                           : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_ff_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = src->data;
        slices[k].out = out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_ff_slice_run, args);
    } else {
        poet_pmap_ff_slice_run(&slices[0]);
    }
    return out;
}

typedef struct {
    const double* data;
    long long start;
    long long len;
    double part;
    double (*f)(double, double);
} poet_preduce_ff_slice;

static void poet_preduce_ff_slice_run(void* p) {
    poet_preduce_ff_slice* s = (poet_preduce_ff_slice*)p;
    double acc = s->data[s->start];
    for (long long i = 1; i < s->len; ++i) {
        acc = s->f(acc, s->data[s->start + i]);
    }
    s->part = acc;
}

static double poet_preduce_ff(double (*f)(double, double), poet_lf* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    if (src->len < POET_POOL_SIZE * 2) {
        double acc = src->data[0];
        for (long long i = 1; i < src->len; ++i) {
            acc = f(acc, src->data[i]);
        }
        return acc;
    }
    int g = POET_BATCH_SLICES;
    long long chunk = (src->len + g - 1) / g;
    poet_preduce_ff_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    int used = 0;
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        if (len <= 0) break;
        slices[used].data = src->data;
        slices[used].start = start;
        slices[used].len = len;
        slices[used].part = 0;
        slices[used].f = f;
        args[used] = &slices[used];
        ++used;
    }
    poet_pool_run_all(used, poet_preduce_ff_slice_run, args);
    double acc = slices[0].part;
    for (int k = 1; k < used; ++k) {
        acc = f(acc, slices[k].part);
    }
    return acc;
}

/* String kernels: the mapped function returns a scratch-pool pointer, and
   the result list's data points into that pool. String lists are the one
   place where the pool is shared between threads, so the kernel builds on
   the parent's pool after the task joined (all pool writes happen on one
   thread). */
typedef struct {
    const char* const* data;
    long long len;
    const char** out;
    const char* (*f)(const char*);
} poet_pmap_ss_args;

typedef struct {
    const char* const* data;
    const char** out;
    long long start;
    long long len;
    const char* (*f)(const char*);
} poet_pmap_ss_slice;

static void poet_pmap_ss_slice_run(void* p) {
    poet_pmap_ss_slice* s = (poet_pmap_ss_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        /* copy into caller-lifetime memory: the worker's scratch is
           reclaimed after every pool task */
        s->out[s->start + i] = poet_gcopy_str(s->f(s->data[s->start + i]));
    }
}

static poet_ls poet_pmap_ss(void (*unused)(void*), poet_ls* src,
                            const char* (*f)(const char*)) {
    (void)unused;
    poet_ls out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (const char**)poet_xmalloc((size_t)out.cap * sizeof(const char*));
    if (src->len > 0) {
        int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                               : (int)((src->len + 1) / 2);
        if (g < 1) g = 1;
        long long chunk = (src->len + g - 1) / g;
        poet_pmap_ss_slice slices[POET_BATCH_SLICES];
        void* args[POET_BATCH_SLICES];
        for (int k = 0; k < g; ++k) {
            long long start = (long long)k * chunk;
            long long len = src->len - start;
            if (len > chunk) len = chunk;
            slices[k].data = src->data;
            slices[k].out = out.data;
            slices[k].start = start;
            slices[k].len = len;
            slices[k].f = f;
            args[k] = &slices[k];
        }
        if (g > 1) {
            poet_pool_run_all(g, poet_pmap_ss_slice_run, args);
        } else {
            poet_pmap_ss_slice_run(&slices[0]);
        }
        /* results were copied to caller-lifetime memory inside the
           slice run, so nothing here points into worker scratch */
    }
    return out;
}

static const char* poet_preduce_ss(const char* (*f)(const char*, const char*),
                                   poet_ls* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    const char* acc = src->data[0];
    for (long long i = 1; i < src->len; ++i) {
        acc = f(acc, src->data[i]);
    }
    return acc;
}

'''


class Codegen:
    def __init__(self, analyzer, file):
        self.a = analyzer
        self.file = file
        self.out = []
        self.indent = 0
        self.current_function = None
        self.temp_n = 0
        self._pmap_fns = set()
        self._preduce_fns = set()
        self._spawn_defs = []
        self._struct_list_sfx = set()
        self._struct_kernels = set()
        self._pmap_mixed = {}
        self._preduce_mixed = {}
        self._preduce_kernel_fns = set()
        self._pfilter_fns = set()

    def _list_len_of(self, name, ty):
        if ty is None or ty.kind != 'List':
            return None
        cnode = self.a.consts.get(name)
        if cnode is not None:
            v = getattr(cnode, '_value', None)
            if isinstance(v, list):
                return len(v)
            return None
        decl = self.a.top_vars.get(name)
        if decl is not None:
            return getattr(decl, '_list_len', None)
        return None

    def _list_len_of_expr(self, expr, ty):
        if ty is None or ty.kind != 'List':
            return None
        if isinstance(expr, ListLit):
            return len(expr.items)
        if isinstance(expr, Name):
            return self._list_len_of(expr.name, ty)
        return None

    def _struct_field_ctype(self, sname, field):
        """C type of a struct field: canonical refinement from checked
        struct literals (set during analysis), else positional inference
        from the first initializer."""
        decl = self.a.structs[sname]
        idx = decl.fields.index(field)
        fts = getattr(decl, '_field_types', None)
        if fts is not None and idx in fts:
            vt = fts[idx]
            if vt.kind == 'List':
                raise PoetError(f'struct field {field!r} of {sname} cannot be a list',
                                None, None, None, 'semantic')
            if vt.kind == 'Struct':
                return f'poet_s_{vt.element}'
            return self.ty_c(vt)
        # find the first StructInit for this struct
        init = self._first_struct_init(sname)
        if init is not None and idx < len(init.values):
            vt = getattr(init.values[idx], '_ty', None)
            if vt is not None and vt.kind != 'Any':
                if vt.kind == 'List':
                    raise PoetError(f'struct field {field!r} of {sname} cannot be a list',
                                    None, None, None, 'semantic')
                if vt.kind == 'Struct':
                    return f'poet_s_{vt.element}'
                return self.ty_c(vt)
        return '__int128'

    def _struct_has_strings(self, sname):
        """True when any field of the struct is a string."""
        for fname in self.a.structs[sname].fields:
            if self._struct_field_ctype(sname, fname) == 'const char*':
                return True
        return False

    def _first_struct_init(self, sname):
        stack = list(self.a.program)
        while stack:
            node = stack.pop()
            if isinstance(node, VarDecl) and isinstance(node.value, StructInit) and \
                    node.value.sname == sname:
                return node.value
            if isinstance(node, FuncDecl):
                stack.extend(node.body)
            elif isinstance(node, IfStmt):
                stack.extend(node.then_block); stack.extend(node.else_block)
            elif isinstance(node, ForStmt):
                stack.extend(node.body)
            elif isinstance(node, WhileStmt):
                stack.extend(node.body)
        return None

    def _elem_suffix(self, elem_ty):
        """C struct suffix for a list element type."""
        k = elem_ty.kind if elem_ty is not None and elem_ty.kind != 'Any' else 'Int'
        if k == 'Float':
            return 'f'
        if k == 'String':
            return 's'
        if k == 'Struct' and elem_ty is not None and elem_ty.element:
            sfx = f'st_{elem_ty.element}'
            self._struct_list_sfx.add(f'st_{elem_ty.element}')
            return sfx
        return 'i'

    def _is_dynamic_list(self, name):
        """True for local (non-static, non-const) lists: top-level non-static
        vars and function locals. False for consts, static (x!:) lists,
        fixed-size views, and function parameters."""
        if name in self.a.consts:
            return False
        top = self.a.top_vars.get(name)
        if top is not None:
            return not top.static
        if self.current_function is not None and \
                any(p.name == name for p in self.current_function.params):
            return False  # parameter: fixed-size (pointer, len) view
        return True  # function-local -> dynamic

    def _elem_c(self, ty):
        """C spelling of a kernel value type (param or return)."""
        if ty is not None and ty.kind == 'Float':
            return 'double'
        if ty is not None and ty.kind == 'String':
            return 'const char*'
        if ty is not None and ty.kind == 'Struct':
            return f'poet_s_{ty.element}'
        return '__int128'

    def _list_c_type(self, ty):
        suffix = self._elem_suffix(ty.element)
        return f'poet_l{suffix}'

    def _list_suffix(self, ty):
        return self._elem_suffix(ty.element)

    def _index_assign_expr(self, node):
        """Expression-position element assignment `l[i] :: v` needs an
        assignable lvalue; expr_c(Index) yields a value (poet_at/dyn_get)."""
        r = self.expr_c(node.right)
        return f'({self._element_lvalue(node.left)} = {r})'

    @staticmethod
    def _elem_kind(bt):
        """Element kind of a list type; 'Int' when unknown (legacy path)."""
        if bt is not None and bt.kind == 'List' and bt.element is not None:
            return bt.element.kind
        return 'Int'

    def _element_lvalue(self, node):
        """Assignable C lvalue for a list element `base[index]`, any element
        kind (Int/Float/String/Struct), any storage (dynamic/static/param)."""
        idx = self.expr_c(node.index)
        if isinstance(node.base, Name):
            name = node.base.name
            bt = getattr(node.base, '_ty', None)
            if bt is None or bt.kind != 'List':
                decl = self.a.top_vars.get(name)
                if decl is not None:
                    bt = getattr(decl, '_ty', None)
            if bt is not None and bt.kind == 'List' and self._is_dynamic_list(name):
                sfx = self._list_suffix(bt)
                return f'(*poet_dyn_at_{sfx}(&{c_name(name)}, {idx}))'
            ek = self._elem_kind(bt)
            length = self._indexable_len(node.base)
            is_param = self.current_function is not None and \
                any(p.name == name for p in self.current_function.params)
            if ek == 'Struct':
                # struct storage is a plain C array/pointer of the struct type
                if length is not None:
                    return f'({c_name(name)})[poet_checked_idx({idx}, {length}LL)]'
                if is_param:
                    return f'({c_name(name)})[poet_checked_idx({idx}, {c_name(name)}_len)]'
                return f'({c_name(name)})[{idx}]'
            if ek == 'Float':
                at = 'poet_at_ref_f'
            elif ek == 'String':
                at = 'poet_at_ref_s'
            else:
                at = 'poet_at_ref'
            if length is not None:
                return f'(*{at}({c_name(name)}, {idx}, {length}LL))'
            if is_param:
                return f'(*{at}({c_name(name)}, {idx}, {c_name(name)}_len))'
            return f'({c_name(name)})[{idx}]'
        return f'({self.expr_c(node.base)})[{idx}]'

    def _member_lvalue(self, node):
        """Assignable C lvalue for `obj.field`; obj may be an Index (a list
        element), which must not be read as an rvalue (poet_at/dyn_get)."""
        if isinstance(node.obj, Index):
            return f'({self._element_lvalue(node.obj)}).{c_name(node.field)}'
        return f'({self.expr_c(node.obj)}).{c_name(node.field)}'

    def _indexable_len(self, base):
        if isinstance(base, ListLit):
            return len(base.items)
        if isinstance(base, Name):
            if self.current_function is not None and \
                    any(p.name == base.name for p in self.current_function.params):
                return None  # param: runtime length (name_len), poet_at uses it
            decl = self.a.top_vars.get(base.name)
            if decl is not None:
                length = getattr(decl, '_list_len', None)
                if length:
                    return length
        return None

    def line(self, s):
        self.out.append('    ' * self.indent + s)

    # -- type mapping --
    def ty_c(self, ty):
        if ty is None or ty.kind == 'Any':
            return '__int128'
        if ty.kind == 'Int':
            return '__int128'
        if ty.kind == 'Float':
            return 'double'
        if ty.kind == 'String':
            return 'const char*'
        if ty.kind == 'Bool':
            return 'int'
        if ty.kind == 'Void':
            return 'void'
        if ty.kind == 'List':
            return self._list_c_type(ty)
        if ty.kind == 'Struct':
            return f'poet_s_{ty.element}'
        if ty.kind == 'Result':
            return 'poet_res'
        if ty.kind == 'Handle':
            return 'poet_h*'
        if ty.kind == 'Func':
            target = ty.element
            tfn = self.a.functions.get(target) if target else None
            if tfn is None:
                return 'void*'
            return f'poet_fn_{target}'
        return 'long long'

    def ty_or_default(self, node, default=INT):
        t = getattr(node, '_ty', None)
        return t if t is not None else default

    def c_default(self, ty):
        if ty is None:
            return '0'
        if ty.kind == 'List':
            return '{ 0, 0, NULL }'
        if ty.kind == 'Float':
            return '0.0'
        if ty.kind == 'String':
            return '""'
        if ty.kind == 'Bool':
            return '0'
        if ty.kind == 'Handle':
            return 'NULL'
        return '0'

    def c_literal_for(self, v):
        if isinstance(v, bool):
            return '1' if v else '0'
        if isinstance(v, float):
            s = str(v)
            return s if ('.' in s or 'e' in s or 'E' in s) else s + '.0'
        if isinstance(v, int):
            return f'{v}LL'
        if isinstance(v, str):
            return '"' + (v.replace('\\', '\\\\').replace('"', '\\"')
                          .replace('\n', '\\n').replace('\t', '\\t').replace('\r', '\\r')) + '"'
        raise PoetError('cannot emit a literal for this value', None, None, None, 'semantic')

    # -- declarations --
    def var_decl_c(self, node, raw_name, static=False):
        name = c_name(raw_name)
        ty = self.ty_or_default(node)
        prefix = 'static ' if static else ''
        if ty.kind == 'List':
            if static:
                # static (x!:) lists stay fixed-size arrays
                n = getattr(node, '_list_len', 0)
                if n == 0:
                    n = 1
                elem = self.ty_c(ty.element) if ty.element is not None and ty.element.kind != 'Any' else '__int128'
                if isinstance(node.value, ListLit) and node.value.items:
                    elems = ', '.join(self.expr_c(it) for it in node.value.items)
                    return f'{prefix}{elem} {name}[{n}] = {{ {elems} }};'
                return f'{prefix}{elem} {name}[{n}] = {{ {self.c_default(ty.element)} }};'
            # local list: dynamic header
            suffix = self._list_suffix(ty)
            if isinstance(node.value, ListLit):
                items = node.value.items
                elems = ', '.join(self.expr_c(it) for it in items)
                cty = self._list_c_type(ty)
                elem = (self.ty_c(ty.element) if ty.element is not None
                        and ty.element.kind != 'Any' else '__int128')
                return (f'{cty} {name} = {{ {len(items)}LL, {len(items)}LL, '
                        f'(void*)0 }};\n'
                        f'{{ static {elem[6:] if elem.startswith('const ') else elem} __init_{name}[] = {{ {elems} }};\n'
                        f'  {name}.data = poet_xmalloc(sizeof({elem}) * {len(items)});\n'
                        f'  memcpy({name}.data, __init_{name}, sizeof(__init_{name})); }}')
            return f'{self._list_c_type(ty)} {name} = {{ 0LL, 0LL, (void*)0 }};'
        return f'{prefix}{self.ty_c(ty)} {name} = {self.expr_c(node.value) if node.value is not None else self.c_default(ty)};'

    # -- top-level globals ------------------------------------------------
    #
    # A non-static global lives at file scope (so functions can read and write
    # it) and is initialized inside main, in program order. Statics (x!:) and
    # consts are already file-scope; see emit().

    def emit_globals(self):
        """File-scope declarations for non-static globals, before functions."""
        any_decl = False
        for name, node in self.a.top_vars.items():
            if node.static:
                continue
            ty = self.ty_or_default(node)
            cname = c_name(name)
            if ty.kind == 'List':
                self.line(f'static {self._list_c_type(ty)} {cname} = '
                          f'{{ 0LL, 0LL, (void*)0 }};')
            else:
                self.line(f'static {self.ty_c(ty)} {cname};')
            any_decl = True
        if any_decl:
            self.line('')

    def emit_global_init(self, node):
        """Initialize a hoisted global inside main (assignment form)."""
        name = c_name(node.name)
        ty = self.ty_or_default(node)
        if ty.kind == 'List':
            sfx = self._list_suffix(ty)
            if isinstance(node.value, ListLit):
                self.emit_dyn_list_init(name, ty, node.value.items)
                return
            if isinstance(node.value, Name):
                self.line(f'{name} = poet_copy_{sfx}(&{c_name(node.value.name)});')
                return
            self.line(f'{name} = {self.expr_c(node.value)};')
            return
        init = (self.expr_c(node.value) if node.value is not None
                else self.c_default(ty))
        self.line(f'{name} = {init};')

    def _scan_thread_kernels(self, program):
        """Pre-scan for pmap/preduce function names so adapters can be
        emitted before main (which uses them)."""
        def scan_expr(e):
            if e is None:
                return
            if isinstance(e, Call):
                if e.func == 'pfilter' and isinstance(e.args[0], Name):
                    self._pfilter_fns.add(e.args[0].name)
                if e.func == 'pmap' and isinstance(e.args[0], Name):
                    self._pmap_fns.add(e.args[0].name)
                    kfn = self.a.functions.get(e.args[0].name)
                    if kfn is not None and kfn.pure and len(kfn.params) == 1:
                        pt = kfn.param_types[0]
                        rt = kfn.return_ty
                        if pt is not None and rt is not None and \
                                self._elem_c(pt) != self._elem_c(rt):
                            self._pmap_mixed[kfn.name] = (pt, rt)
                if e.func == 'preduce' and isinstance(e.args[0], Name):
                    self._preduce_fns.add(e.args[0].name)
                    kfn = self.a.functions.get(e.args[0].name)
                    if kfn is not None and kfn.pure and len(kfn.params) == 2:
                        at = kfn.param_types[0]
                        et = kfn.param_types[1]
                        if at is not None and et is not None and \
                                self._elem_c(at) != self._elem_c(et):
                            self._preduce_mixed[kfn.name] = (at, et)
                for a in e.args:
                    scan_expr(a)
            elif isinstance(e, Binary):
                scan_expr(e.left); scan_expr(e.right)
            elif isinstance(e, Unary):
                scan_expr(e.operand)
            elif isinstance(e, Ternary):
                scan_expr(e.cond); scan_expr(e.then); scan_expr(e.else_)
            elif isinstance(e, InterpStr):
                for kind, p in e.parts:
                    if kind == 'expr':
                        scan_expr(p)
            elif isinstance(e, ListLit):
                for it in e.items:
                    scan_expr(it)
            elif isinstance(e, Index):
                scan_expr(e.base); scan_expr(e.index)
            elif isinstance(e, Member):
                scan_expr(e.obj)
            elif isinstance(e, SpawnExpr):
                for a in e.args:
                    scan_expr(a)

        def scan_stmt(s):
            if isinstance(s, VarDecl):
                if s.value is not None:
                    scan_expr(s.value)
            elif isinstance(s, ConstDecl):
                scan_expr(s.value)
            elif isinstance(s, ExprStmt):
                scan_expr(s.expr)
            elif isinstance(s, ReturnStmt):
                if s.value is not None:
                    scan_expr(s.value)
            elif isinstance(s, IfStmt):
                scan_expr(s.cond)
                for st in s.then_block:
                    scan_stmt(st)
                for st in s.else_block:
                    scan_stmt(st)
            elif isinstance(s, ForStmt):
                scan_expr(s.iterable)
                for st in s.body:
                    scan_stmt(st)
            elif isinstance(s, WhileStmt):
                scan_expr(s.cond)
                for st in s.body:
                    scan_stmt(st)

        for node in program:
            scan_stmt(node)
        for fn in self.a.functions.values():
            for st in fn.node.body:
                scan_stmt(st)

    # -- program --
    def emit(self, program):
        self.out.append(C_RUNTIME)
        # extern declarations: the host provides these symbols (poet_ext_*)
        for fn in self.a.functions.values():
            if getattr(fn, 'is_extern', False):
                ps = ', '.join(self.ty_c(pt) for pt in fn.param_types) or 'void'
                self.line(f'extern {self.ty_c(fn.return_ty)} '
                          f'poet_ext_{c_name(fn.name)}({ps});')
        if any(getattr(fn, 'is_extern', False) for fn in self.a.functions.values()):
            self.line('')
        self._scan_thread_kernels(program)
        self._scan_struct_lists(program)

        # function-pointer typedefs
        seen = set()
        for fn in self.a.functions.values():
            for pt in fn.param_types:
                if pt is not None and pt.kind == 'Func' and pt.element and pt.element not in seen:
                    seen.add(pt.element)
        # also Func-typed locals (var: func_name;)
        for name, node in self.a.top_vars.items():
            vt = getattr(node, '_ty', None)
            if vt is not None and vt.kind == 'Func' and vt.element:
                seen.add(vt.element)
        for target in sorted(seen):
            tfn = self.a.functions.get(target)
            if tfn is None:
                continue
            ret = self.ty_c(tfn.return_ty if tfn.return_ty is not None else VOID)
            ps = [self.ty_c(pt) for pt in tfn.param_types]
            if not ps:
                ps = ['void']
            self.line(f'typedef {ret} (*poet_fn_{target})({", ".join(ps)});')
        if seen:
            self.line('')

        # struct typedefs
        for sname, decl in self.a.structs.items():
            fields = []
            for f in decl.fields:
                ft = self._struct_field_ctype(sname, f)
                fields.append(f'    {ft} {c_name(f)};')
            self.line(f'typedef struct {{')
            for f in fields:
                self.line(f)
            self.line(f'}} poet_s_{sname};')
        if self.a.structs:
            self.line('')

        # per-struct dynamic list helpers, emitted only for the structs
        # actually used as list element types
        for sfx in sorted(self._struct_list_sfx):
            self._emit_struct_list_helpers(sfx)
        if self._struct_list_sfx:
            self.line('')

        # consts
        for name, node in self.a.consts.items():
            ty = node._cty
            if ty.kind == 'String':
                self.line(f'static const char* const {c_name(name)} = {self.c_literal_for(node._value)};')
            elif ty.kind == 'List':
                n = len(node._value)
                elem = self.ty_c(ty.element) if ty.element.kind != 'Any' else 'long long'
                elems = ', '.join(self.c_literal_for(v) for v in node._value)
                self.line(f'static {elem[6:] if elem.startswith('const ') else elem} {c_name(name)}[{n}] = {{ {elems} }};')
            else:
                self.line(f'static const {self.ty_c(ty)} {c_name(name)} = {self.c_literal_for(node._value)};')
        if self.a.consts:
            self.line('')

        # static top-level vars (x!: ...)
        for name, node in self.a.top_vars.items():
            if node.static:
                self.line(self.var_decl_c(node, name, static=True))
        if any(n.static for n in self.a.top_vars.values()):
            self.line('')

        # non-static globals: file-scope declarations, initialized in main
        self.emit_globals()

        # pmap/preduce adapters for the kernels main will reference
        self._emit_pmap_adapters()
        if self._pmap_fns or self._preduce_fns:
            self.line('')

        # functions
        for fn in self.a.functions.values():
            if getattr(fn, 'is_extern', False):
                continue   # declared, not defined: the host links it
            self.emit_function(fn)
            self.line('')

        # main; spawn entry points collected during main's generation are
        # inserted before main afterwards (C needs them at file scope)
        main_start = len(self.out)
        self.line('void poet_run(void) {')
        self.indent = 1

        for node in program:
            if isinstance(node, (ConstDecl, FuncDecl, ImportStmt, StructDecl)):
                continue
            if isinstance(node, VarDecl):
                if node.static:
                    continue  # emitted at file scope
                if getattr(node, '_is_assign', False):
                    self.emit_statement(node)
                    continue
                # hoisted global: initialize where the declaration was written
                self.emit_global_init(node)
                continue
            self.emit_statement(node)

        self.line('return;')
        self.indent = 0
        self.line('}')
        if self._spawn_defs:
            self.out[main_start:main_start] = self._spawn_defs
            self.out.insert(main_start + len(self._spawn_defs), '')
        # the program body is a re-runnable entry point: a long-lived host
        # calls poet_run() + poet_reset() in a loop (bench/embed_host.c);
        # define POET_NO_MAIN to link against poet_run without a main
        self.line('')
        self.line('#ifndef POET_NO_MAIN')
        self.line('int main(void) {')
        self.line('    poet_run();')
        self.line('    return 0;')
        self.line('}')
        self.line('#endif')
        return '\n'.join(self.out) + '\n'

    def _scan_struct_lists(self, program):
        """Pre-scan for struct-typed lists so their helper blocks are
        emitted before anything references them."""
        def scan_ty(ty):
            if ty is None:
                return
            if ty.kind == 'List' and ty.element is not None \
                    and ty.element.kind == 'Struct' and ty.element.element:
                self._struct_list_sfx.add(f'st_{ty.element.element}')
            if ty.kind == 'List' and ty.element is not None \
                    and ty.element.kind == 'List':
                scan_ty(ty.element)
            if ty.kind == 'List' and ty.element is not None:
                scan_ty(ty.element)

        def scan_fn(fn):
            for pt in fn.param_types:
                scan_ty(pt)
            rt = fn.return_ty
            scan_ty(rt)

        for pairs in (self._pmap_mixed, self._preduce_mixed):
            for tys in pairs.values():
                for t in tys:
                    scan_ty(t)
        for fn in self.a.functions.values():
            scan_fn(fn)
        for name, node in self.a.top_vars.items():
            scan_ty(getattr(node, '_ty', None))
        for node in program:
            scan_ty(getattr(node, '_ty', None))

    def _emit_struct_list_helpers(self, sfx):
        """Emit the dynamic-list helper block for one struct element type.

        The list header shape is the same poet_l trio used for scalar lists
        (len, cap, data), so every existing call site works once the
        per-struct helpers exist. `sfx` is `st_<name>` and the element C
        type is `poet_s_<name>`.
        """
        et = f'poet_s_{sfx[3:]}'
        hs = f'poet_l{sfx}'
        L = self.line
        L(f'typedef struct {{ long long len; long long cap; {et}* data; }} {hs};')
        L('')
        L(f'static void poet_ensure_cap_{sfx}({hs}* l, long long want) {{')
        L('    if (l->cap >= want) return;')
        L('    long long cap = l->cap ? l->cap : 4;')
        L('    while (cap < want) cap *= 2;')
        L(f'    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof({et}), (size_t)cap * sizeof({et}));')
        L('    l->cap = cap;')
        L('}')
        L(f'static void poet_push_{sfx}({hs}* l, {et} v) {{')
        L(f'    poet_ensure_cap_{sfx}(l, l->len + 1);')
        L(f'    l->data[l->len++] = v;')
        L('}')
        L(f'static {et} poet_pop_{sfx}({hs}* l) {{')
        L('    if (l->len == 0) {')
        L('        fprintf(stderr, "runtime error: pop from an empty list\\n");')
        L('        exit(1);')
        L('    }')
        L('    return l->data[--l->len];')
        L('}')
        L(f'static void poet_insert_{sfx}({hs}* l, long long i, {et} v) {{')
        L('    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);')
        L(f'    poet_ensure_cap_{sfx}(l, l->len + 1);')
        L(f'    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof({et}));')
        L('    l->data[i] = v;')
        L('    l->len++;')
        L('}')
        L(f'static {et} poet_remove_{sfx}({hs}* l, long long i) {{')
        L('    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);')
        L(f'    {et} v = l->data[i];')
        L(f'    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof({et}));')
        L('    l->len--;')
        L('    return v;')
        L('}')
        L(f'static {et} poet_dyn_set_{sfx}({hs}* l, long long i, {et} v) {{')
        L('    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);')
        L('    l->data[i] = v;')
        L('    return v;')
        L('}')
        L(f'static {et} poet_dyn_get_{sfx}(const {hs}* l, long long i) {{')
        L('    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);')
        L('    return l->data[i];')
        L('}')
        L(f'static {et}* poet_dyn_at_{sfx}({hs}* l, long long i) {{')
        L('    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);')
        L('    return &l->data[i];')
        L('}')
        L(f'static {hs} poet_copy_{sfx}(const {hs}* src) {{')
        L(f'    {hs} d;')
        L('    d.len = src->len;')
        L('    d.cap = src->len > 0 ? src->len : 4;')
        L(f'    d.data = poet_xmalloc((size_t)d.cap * sizeof({et}));')
        L(f'    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof({et}));')
        L('    return d;')
        L('}')

        # string fields of this struct (spawn args/rets must own them)
        sname_x = sfx[3:]
        string_fields = [f for f in self.a.structs[sname_x].fields
                         if self._struct_field_ctype(sname_x, f) == 'const char*']
        fixup_loop = (f'    for (long long i = 0; i < src->len; ++i) poet_fixup_{sfx}(&d.data[i]);'
                      if string_fields else '')
        if string_fields:
            L(f'static void poet_fixup_{sfx}({et}* v) {{')
            for fname in string_fields:
                L(f'    v->{c_name(fname)} = poet_gcopy_str(v->{c_name(fname)});')
            L('}')
            L(f'static {hs} poet_deepcopy_{sfx}(const {hs}* src) {{')
            L(f'    {hs} d;')
            L('    d.len = src->len;')
            L('    d.cap = src->len > 0 ? src->len : 4;')
            L(f'    d.data = ({et}*)poet_galloc((size_t)d.cap * sizeof({et}));')
            L(f'    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof({et}));')
            L(fixup_loop)
            L('    return d;')
            L('}')
        # caller-lifetime copy for spawn arguments (see poet_gcopy_i)
        L(f'static {hs} poet_gcopy_{sfx}(const {hs}* src) {{')
        L(f'    {hs} d;')
        L('    d.len = src->len;')
        L('    d.cap = src->len > 0 ? src->len : 4;')
        L(f'    d.data = ({et}*)poet_galloc((size_t)d.cap * sizeof({et}));')
        L(f'    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof({et}));')
        if fixup_loop:
            L(fixup_loop)
        L('    return d;')
        L('}')
        # struct kernels: pmap (1-arg) and preduce (2-arg), generic over the
        # struct element type; the kernel adapters are emitted per function
        L(f'typedef struct {{ const {et}* data; {et}* out; long long start; long long len; {et} (*f)({et}); }} poet_pmap_{sfx}_slice;')
        L(f'static void poet_pmap_{sfx}_slice_run(void* p) {{')
        L(f'    poet_pmap_{sfx}_slice* s = (poet_pmap_{sfx}_slice*)p;')
        L('    for (long long i = 0; i < s->len; ++i) {')
        L('        s->out[s->start + i] = s->f(s->data[s->start + i]);')
        if string_fields:
            L(f'        poet_fixup_{sfx}(&s->out[s->start + i]);')
        L('    }')
        L('}')
        L(f'static poet_l{sfx} poet_pmap_{sfx}(void (*unused)(void*), poet_l{sfx}* src, {et} (*f)({et})) {{')
        L('    (void)unused;')
        L(f'    poet_l{sfx} out;')
        L('    out.len = src->len;')
        L('    out.cap = src->len > 0 ? src->len : 4;')
        L(f'    out.data = ({et}*)poet_xmalloc((size_t)out.cap * sizeof({et}));')
        L('    if (src->len == 0) {')
        L('        return out;')
        L('    }')
        L('    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES')
        L('                                       : (int)((src->len + 1) / 2);')
        L('    if (g < 1) g = 1;')
        L('    long long chunk = (src->len + g - 1) / g;')
        L(f'    poet_pmap_{sfx}_slice slices[POET_BATCH_SLICES];')
        L('    void* args[POET_BATCH_SLICES];')
        L('    for (int k = 0; k < g; ++k) {')
        L('        long long start = (long long)k * chunk;')
        L('        long long len = src->len - start;')
        L('        if (len > chunk) len = chunk;')
        L('        slices[k].data = src->data;')
        L('        slices[k].out = out.data;')
        L('        slices[k].start = start;')
        L('        slices[k].len = len;')
        L('        slices[k].f = f;')
        L('        args[k] = &slices[k];')
        L('    }')
        L('    if (g > 1) {')
        L(f'        poet_pool_run_all(g, poet_pmap_{sfx}_slice_run, args);')
        L('    } else {')
        L(f'        poet_pmap_{sfx}_slice_run(&slices[0]);')
        L('    }')
        L('    return out;')
        L('}')
        L(f'static int poet_pfilter_{sfx}_tramp(void* fp, long long ep) {{')
        L(f'    {et} v;')
        L(f'    memcpy(&v, (void*)ep, sizeof({et}));')
        L(f'    return ((int (*)({et}))fp)(v);')
        L('}')
        L(f'static poet_l{sfx} poet_pfilter_{sfx}(void (*unused)(void*), poet_l{sfx}* src, int (*f)({et})) {{')
        L('    (void)unused;')
        L(f'    poet_l{sfx} out;')
        L('    out.cap = src->len > 0 ? src->len : 4;')
        L(f'    out.data = ({et}*)poet_xmalloc((size_t)out.cap * sizeof({et}));')
        L(f'    poet_pfilter_common(src->data, src->len, out.data, &out.len, poet_pfilter_{sfx}_tramp, (void*)f, sizeof({et}));')
        L('    return out;')
        L('}')
        L(f'typedef struct {{ const {et}* data; long long start; long long len; {et} part; {et} (*f)({et}, {et}); }} poet_preduce_{sfx}_slice;')
        L(f'static void poet_preduce_{sfx}_slice_run(void* p) {{')
        L(f'    poet_preduce_{sfx}_slice* s = (poet_preduce_{sfx}_slice*)p;')
        L(f'    {et} acc = s->data[s->start];')
        L('    for (long long i = 1; i < s->len; ++i) {')
        L('        acc = s->f(acc, s->data[s->start + i]);')
        L('    }')
        L('    s->part = acc;')
        if string_fields:
            L(f'    poet_fixup_{sfx}(&s->part);')
        L('}')
        L(f'static {et} poet_preduce_{sfx}({et} (*f)({et}, {et}), poet_l{sfx}* src) {{')
        L('    if (src->len == 0) {')
        L('        fprintf(stderr, "runtime error: preduce of an empty list\\n");')
        L('        exit(1);')
        L('    }')
        L('    if (src->len < POET_POOL_SIZE * 2) {')
        L(f'        {et} acc = src->data[0];')
        L('        for (long long i = 1; i < src->len; ++i) {')
        L('            acc = f(acc, src->data[i]);')
        L('        }')
        L('        return acc;')
        L('    }')
        L('    int g = POET_BATCH_SLICES;')
        L('    long long chunk = (src->len + g - 1) / g;')
        L(f'    poet_preduce_{sfx}_slice slices[POET_BATCH_SLICES];')
        L('    void* args[POET_BATCH_SLICES];')
        L('    int used = 0;')
        L('    for (int k = 0; k < g; ++k) {')
        L('        long long start = (long long)k * chunk;')
        L('        long long len = src->len - start;')
        L('        if (len > chunk) len = chunk;')
        L('        if (len <= 0) break;')
        L('        slices[used].data = src->data;')
        L('        slices[used].start = start;')
        L('        slices[used].len = len;')
        L(f'        memset(&slices[used].part, 0, sizeof({et}));')
        L('        slices[used].f = f;')
        L('        args[used] = &slices[used];')
        L('        ++used;')
        L('    }')
        L(f'    poet_pool_run_all(used, poet_preduce_{sfx}_slice_run, args);')
        L(f'    {et} acc;')
        L('    memcpy(&acc, &slices[0].part, sizeof(acc));')
        L('    for (int k = 1; k < used; ++k) {')
        L('        acc = f(acc, slices[k].part);')
        L('    }')
        L('    return acc;')
        L('}')
        L('')
    def _emit_pmap_adapters(self):
        """pmap/preduce adapters: emitted after main is fully generated so
        the codegen knows which pure functions the kernels map over. They
        are appended after main; C allows that since prototypes come from
        the typedefs above."""
        for fn in self.a.functions.values():
            if not fn.pure:
                continue
            if fn.name not in self._pmap_fns and fn.name not in self._preduce_fns \
                    and fn.name not in self._pfilter_fns:
                continue
            # forward declaration so the adapter can call the real function
            decl_ps = [self.ty_c(pt) for pt in fn.param_types]
            self.line(f'static {self.ty_c(fn.return_ty if fn.return_ty is not None else VOID)} '
                      f'{c_name(fn.name)}({", ".join(decl_ps)});')
        for fn in self.a.functions.values():
            if not fn.pure:
                continue
            if fn.name in self._pmap_fns:
                # param C type follows the kernel's parameter (the elem type
                # the list pins), return C type follows the kernel's return
                pt = fn.param_types[0] if fn.param_types else None
                pc = self._elem_c(pt)
                rc = self._elem_c(fn.return_ty)
                rtk = fn.return_ty.kind if fn.return_ty is not None else 'Int'
                ptk = pt.kind if pt is not None else 'Int'
                if rc == 'double' and ptk in ('Int', 'Bool'):
                    arg = 'poet_i2f(v)'
                elif ptk == 'Float' and rtk in ('Int', 'Bool'):
                    arg = 'poet_f2i(v)'
                else:
                    arg = 'v'
                self.line(f'static {rc} poet_map_fn_{c_name(fn.name)}(')
                self.line(f'    {pc} v) {{')
                self.line(f'    return {c_name(fn.name)}({arg});')
                self.line('}')
            if fn.name in self._preduce_fns:
                # param 0 is the accumulator, param 1 the list element;
                # for same-type kernels both spellings coincide
                ac = self._elem_c(fn.param_types[0] if fn.param_types else None)
                ec = self._elem_c(fn.param_types[1]
                                  if len(fn.param_types) > 1 else None)
                self.line(f'static {ac} poet_reduce_fn_{c_name(fn.name)}(')
                self.line(f'    {ac} a, {ec} b) {{')
                self.line(f'    return {c_name(fn.name)}(a, b);')
                self.line('}')
            if fn.name in self._pfilter_fns:
                # the predicate takes the list element type; the elem type
                # was pinned from the list, so the param C type is what the
                # kernel passes through
                pt = fn.param_types[0] if fn.param_types else None
                if pt is not None and pt.kind == 'Float':
                    pc = 'double'
                elif pt is not None and pt.kind == 'String':
                    pc = 'const char*'
                elif pt is not None and pt.kind == 'Struct':
                    pc = f'poet_s_{pt.element}'
                else:
                    pc = '__int128'
                self.line(f'static int poet_filter_fn_{c_name(fn.name)}(')
                self.line(f'    {pc} v) {{')
                self.line(f'    return {c_name(fn.name)}(v);')
                self.line('}')
        # mixed element/return pmap kernels: same slice shape as the
        # struct kernels, but the in/out element types differ per pair
        for fname, (pt, rt) in sorted(self._pmap_mixed.items()):
            cn = c_name(fname)
            ic, oc = self._elem_c(pt), self._elem_c(rt)
            ih, oh = f'poet_l{self._elem_suffix(pt)}', f'poet_l{self._elem_suffix(rt)}'
            self.line(f'typedef struct {{ const {ic}* data; {oc}* out; '
                      f'long long start; long long len; {oc} (*f)({ic}); }} '
                      f'poet_pmap_mix_{cn}_slice;')
            self.line(f'static void poet_pmap_mix_{cn}_slice_run(void* p) {{')
            self.line(f'    poet_pmap_mix_{cn}_slice* s = '
                      f'(poet_pmap_mix_{cn}_slice*)p;')
            self.line('    for (long long i = 0; i < s->len; ++i) {')
            if rt.kind == 'String':
                self.line('        s->out[s->start + i] = poet_gcopy_str(')
                self.line('            s->f(s->data[s->start + i]));')
            else:
                self.line('        s->out[s->start + i] = '
                          's->f(s->data[s->start + i]);')
                if rt.kind == 'Struct' and self._struct_has_strings(rt.element):
                    self.line(f'        poet_fixup_st_{rt.element}(')
                    self.line('            &s->out[s->start + i]);')
            self.line('    }')
            self.line('}')
            self.line(f'static {oh} poet_pmap_mix_{cn}(')
            self.line(f'        void (*unused)(void*), {ih}* src, {oc} (*f)({ic})) {{')
            self.line('    (void)unused;')
            self.line(f'    {oh} out;')
            self.line('    out.len = src->len;')
            self.line('    out.cap = src->len > 0 ? src->len : 4;')
            self.line(f'    out.data = ({oc}*)poet_xmalloc(')
            self.line(f'        (size_t)out.cap * sizeof({oc}));')
            self.line('    if (src->len == 0) {')
            self.line('        return out;')
            self.line('    }')
            self.line('    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES')
            self.line('                                       : (int)((src->len + 1) / 2);')
            self.line('    if (g < 1) g = 1;')
            self.line('    long long chunk = (src->len + g - 1) / g;')
            self.line(f'    poet_pmap_mix_{cn}_slice slices[POET_BATCH_SLICES];')
            self.line('    void* args[POET_BATCH_SLICES];')
            self.line('    for (int k = 0; k < g; ++k) {')
            self.line('        long long start = (long long)k * chunk;')
            self.line('        long long len = src->len - start;')
            self.line('        if (len > chunk) len = chunk;')
            self.line(f'        slices[k].data = (const {ic}*)src->data;')
            self.line(f'        slices[k].out = ({oc}*)out.data;')
            self.line('        slices[k].start = start;')
            self.line('        slices[k].len = len;')
            self.line('        slices[k].f = f;')
            self.line('        args[k] = &slices[k];')
            self.line('    }')
            self.line('    if (g > 1) {')
            self.line(f'        poet_pool_run_all(g, poet_pmap_mix_{cn}_slice_run, args);')
            self.line('    } else {')
            self.line(f'        poet_pmap_mix_{cn}_slice_run(&slices[0]);')
            self.line('    }')
            self.line('    return out;')
            self.line('}')
        # mixed accumulator/element preduce kernels: a fold with a zero
        # seed, run on the calling thread - parallel two-phase reduction
        # needs a combiner over accumulators, which a mixed reducer
        # (f: acc, elem) does not provide
        for fname, (at, et) in sorted(self._preduce_mixed.items()):
            cn = c_name(fname)
            ac = self._elem_c(at)
            ec = self._elem_c(et)
            ih = f'poet_l{self._elem_suffix(et)}'
            if ac == 'double':
                seed = '0.0'
            elif ac == 'const char*':
                seed = '""'
            elif ac.startswith('poet_s_'):
                seed = f'({ac}){{0}}'
            else:
                seed = '0'
            self.line(f'static {ac} poet_preduce_mix_{cn}(')
            self.line(f'        {ac} (*f)({ac}, {ec}), {ih}* src) {{')
            self.line('    if (src->len == 0) {')
            self.line('        fprintf(stderr, "preduce over an empty list\\n");')
            self.line('        exit(1);')
            self.line('    }')
            self.line(f'    {ac} acc = {seed};')
            self.line('    for (long long i = 0; i < src->len; ++i) {')
            self.line('        acc = f(acc, src->data[i]);')
            self.line('    }')
            self.line('    return acc;')
            self.line('}')


    def _prepare_lazy_lists(self, program):
        """Kept for compatibility; dynamic lists need no lazy sizing."""
        return

    def _find_first_list_assign(self, program, name):
        for node in program:
            if isinstance(node, ExprStmt) and isinstance(node.expr, Binary) and node.expr.op == '::':
                left, right = node.expr.left, node.expr.right
                if isinstance(left, Name) and left.name == name:
                    rt = getattr(right, '_ty', None)
                    if rt is not None and rt.kind == 'List':
                        rl = self._list_len_of_expr(right, rt)
                        if rl:
                            return rl
        return None

    # -- functions --
    def emit_function(self, fn):
        params = []
        for p, ty in zip(fn.params, fn.param_types):
            if ty is not None and ty.kind == 'List':
                elem = self.ty_c(ty.element) if ty.element is not None and ty.element.kind != 'Any' else '__int128'
                cv = 'const ' if p.const else ''
                params.append(f'{cv}{elem}* {c_name(p.name)}')
                params.append(f'long long {c_name(p.name)}_len')
            else:
                t = self.ty_c(ty)
                if p.const:
                    t = f'const {t}'
                params.append(f'{t} {c_name(p.name)}')
        ret = self.c_return_type(fn)
        self.line(f'{ret} {c_name(fn.name)}({", ".join(params)}) {{')
        self.indent = 1
        prev = self.current_function
        self.current_function = fn
        try:
            body = fn.node.body
            implicit = self._implicit_return_stmt(fn)
            n = len(body)
            for idx, st in enumerate(body):
                if implicit is not None and idx == n - 1 and implicit[0] is st:
                    self.line(f'return {self.expr_c(st.expr)};')
                else:
                    self.emit_statement(st)
        finally:
            self.current_function = prev
        self.indent = 0
        self.line('}')

    def _implicit_return_stmt(self, fn):
        """The last ExprStmt becomes the return value when the function's
        inferred return type is not Void and there is no trailing return."""
        if fn.return_ty is None or fn.return_ty.kind == 'Void':
            return None
        body = fn.node.body
        if not body:
            return None
        last = body[-1]
        if isinstance(last, ReturnStmt):
            return None
        if isinstance(last, ExprStmt):
            t = getattr(last.expr, '_ty', None)
            if t is not None and t.kind != 'Void':
                return (last, )
        return None

    def c_return_type(self, fn):
        rt = fn.return_ty
        if rt is None or rt.kind == 'Void':
            return 'void'
        if rt.kind == 'List':
            return self._list_c_type(rt)
        return self.ty_c(rt)

    # -- statements --
    def emit_statement(self, node):
        if isinstance(node, ImportStmt):
            return
        if isinstance(node, ConstDecl):
            return
        if isinstance(node, FuncDecl):
            return
        if isinstance(node, StructDecl):
            return
        if isinstance(node, VarDecl):
            if node.value is None:
                if getattr(node, '_bare_return', False):
                    self.line(f'return {c_name(node.name)};')
                return  # bare 'x;' repeat: no-op (var already declared)
            if getattr(node, '_is_assign', False):
                self.emit_assign_stmt(node.name, node.value)
                return
            # fresh declaration
            ty = self.ty_or_default(node)
            if ty.kind == 'Struct':
                self.line(f'{self.ty_c(ty)} {c_name(node.name)} = {self.expr_c(node.value)};')
                return
            if ty.kind == 'List':
                if isinstance(node.value, Name) and \
                        getattr(node.value, '_ty', None) is not None and \
                        getattr(node.value, '_ty').kind == 'List':
                    sfx = self._list_suffix(ty)
                    self.line(f'poet_l{sfx} {c_name(node.name)} = '
                              f'poet_copy_{sfx}(&{c_name(node.value.name)});')
                    return
                if isinstance(node.value, Call):
                    sfx = self._list_suffix(ty)
                    self.line(f'poet_l{sfx} {c_name(node.name)} = {self.expr_c(node.value)};')
                    return
                self.line(self.var_decl_c(node, node.name))
                return
            init = self.expr_c(node.value) if node.value is not None else self.c_default(ty)
            self.line(f'{self.ty_c(ty)} {c_name(node.name)} = {init};')
            return
        if isinstance(node, IfStmt):
            self.line(f'if ({self.expr_c(node.cond)}) {{')
            self.indent += 1
            self.emit_block(node.then_block)
            self.indent -= 1
            if node.else_block:
                self.line('} else {')
                self.indent += 1
                self.emit_block(node.else_block)
                self.indent -= 1
            self.line('}')
            return
        if isinstance(node, ForStmt):
            self.emit_for(node)
            return
        if isinstance(node, WhileStmt):
            self.line(f'while ({self.expr_c(node.cond)}) {{')
            self.indent += 1
            self.emit_block(node.body)
            self.indent -= 1
            self.line('}')
            return
        if isinstance(node, BreakStmt):
            self.line('break;')
            return
        if isinstance(node, ContinueStmt):
            self.line('continue;')
            return
        if isinstance(node, SwitchStmt):
            subj = self.expr_c(node.subject)
            sty = getattr(node.subject, '_ty', None)
            if sty is not None and sty.kind == 'Int':
                subj = f'(long long)({subj})'
            self.line(f'switch ({subj}) {{')
            self.indent += 1
            for value, body in node.cases:
                self.line(f'case {self.expr_c(value)}:')
                self.indent += 1
                self.emit_block(body)
                self.line('break;')
                self.indent -= 1
            self.indent -= 1
            self.line('}')
            return
        if isinstance(node, ReturnStmt):
            fn = self.current_function
            if fn is not None and self.c_return_type(fn) == 'void':
                if node.value is not None:
                    t = getattr(node.value, '_ty', None)
                    if t is not None and t.kind != 'Void':
                        raise PoetError(f"function '{fn.name}' is void but returns a value",
                                        node.line, node.col, 'semantic')
                self.line('return;')
            else:
                t = getattr(node.value, '_ty', None)
                if t is not None and t.kind == 'List':
                    sfx = self._list_suffix(t)
                    self.line(f'return poet_copy_{sfx}(&{self.expr_c(node.value)});')
                else:
                    self.line(f'return {self.expr_c(node.value)};')
            return
        if isinstance(node, ExprStmt):
            expr = node.expr
            if isinstance(expr, Binary) and expr.op == '::' and isinstance(expr.left, Member):
                self.line(f'{self._member_lvalue(expr.left)} = {self.expr_c(expr.right)};')
                return
            if isinstance(expr, Binary) and expr.op == '::' and isinstance(expr.left, Index):
                if not isinstance(expr.left.base, Name):
                    raise PoetError('element assignment target must be a list variable',
                                    node.line, node.col, 'semantic')
                self.line(f'{self._element_lvalue(expr.left)} = {self.expr_c(expr.right)};')
                return
            if isinstance(expr, Binary) and expr.op == '::' and isinstance(expr.left, Name):
                self.emit_assign_stmt(expr.left.name, expr.right)
                return
            if isinstance(expr, Call) and expr.func == 'log':
                self.emit_log(expr)
                return
            if isinstance(expr, Call) and expr.func in ('push', 'insert'):
                a0 = self.expr_c(expr.args[0])
                lt = getattr(expr.args[0], '_ty')
                sfx = self._list_suffix(lt)
                if expr.func == 'push':
                    self.line(f'poet_push_{sfx}(&{a0}, {self.expr_c(expr.args[1])});')
                else:
                    self.line(f'poet_insert_{sfx}(&{a0}, {self.expr_c(expr.args[1])}, '
                              f'{self.expr_c(expr.args[2])});')
                return
            self.line(f'{self.expr_c(expr)};')
            return
        if isinstance(node, ExternDecl):
            return   # prototype emitted in emit(); the host defines the symbol
        raise PoetError(f'unhandled statement {type(node).__name__}', node.line, node.col, 'semantic')

    def emit_dyn_list_init(self, name, ty, items):
        """In-place re-init of a dynamic list `name` to the given literal items.
        Allocates fresh storage, resets len/cap, copies the elements. Reused by
        global init and by `name: (a, b, c);` reassignment."""
        if not items:
            self.line(f'{name} = ({self._list_c_type(ty)}){{ 0LL, 0LL, (void*)0 }};')
            return
        elem = (self.ty_c(ty.element) if ty.element is not None
                and ty.element.kind != 'Any' else '__int128')
        elems = ', '.join(self.expr_c(it) for it in items)
        n = len(items)
        self.line('{')
        self.indent += 1
        self.line(f'static {elem[6:] if elem.startswith('const ') else elem} __init_{name}[] = {{ {elems} }};')
        self.line(f'{name}.data = poet_xmalloc(sizeof({elem}) * {n});')
        self.line(f'{name}.len = {name}.cap = {n}LL;')
        self.line(f'memcpy({name}.data, __init_{name}, sizeof(__init_{name}));')
        self.indent -= 1
        self.line('}')

    def emit_assign_stmt(self, name, value):
        target = self._target_list_info(name)
        if target is not None:
            ty = target
            if self._is_dynamic_list(name):
                if isinstance(value, ListLit):
                    self.emit_dyn_list_init(c_name(name), ty, value.items)
                    return
                sfx = self._list_suffix(ty)
                self.line(f'{c_name(name)} = poet_copy_{sfx}(&{self.expr_c(value)});')
            else:
                self.line(f'memcpy({c_name(name)}, {self.expr_c(value)}, sizeof({self.expr_c(value)}));')
            return
        self.line(f'{c_name(name)} = {self.expr_c(value)};')

    def _target_list_info(self, name):
        """Returns Ty when the assignment target is a list variable."""
        node = self.a.top_vars.get(name)
        if node is not None:
            ty = getattr(node, '_ty', None)
            if ty is not None and ty.kind == 'List':
                return ty
        return None

    def emit_log(self, call):
        arg = call.args[0]
        t = getattr(arg, '_ty', None) or INT
        c = self.expr_c(arg)
        if t.kind == 'String':
            self.line(f'poet_log_str({c});')
        elif t.kind == 'Float':
            self.line(f'poet_log_float({c});')
        elif t.kind == 'Bool':
            self.line(f'poet_log_bool({c});')
        else:
            self.line(f'poet_log_i128({c});')

    def emit_for(self, node):
        it = node.iterable
        if isinstance(it, Call) and it.func == 'range':
            start = self.expr_c(it.args[0])
            end = self.expr_c(it.args[1])
            self.line(f'for (__int128 {c_name(node.var)} = {start}; {c_name(node.var)} < {end}; ++{c_name(node.var)}) {{')
            self.indent += 1
            self.emit_block(node.body)
            self.indent -= 1
            self.line('}')
            return
        t = getattr(it, '_ty', None)
        if isinstance(it, ListLit):
            n = len(it.items)
            elem_ty = t.element if t is not None else INT
            elem = self.ty_c(elem_ty) if elem_ty.kind != 'Any' else 'long long'
            self.line(f'{{ const {elem} __arr[] = {{ {", ".join(self.expr_c(x) for x in it.items)} }};')
            self.line(f'    for (size_t __i = 0; __i < {n}; ++__i) {{')
            self.indent += 1
            self.line(f'{elem} {c_name(node.var)} = __arr[__i];')
            self.emit_block(node.body)
            self.indent -= 1
            self.line('}')
            self.line('}')
            return
        if isinstance(it, Name):
            elem_ty = t.element if t.element is not None else INT
            elem = self.ty_c(elem_ty) if elem_ty.kind != 'Any' else '__int128'
            if self._is_dynamic_list(it.name):
                sfx = self._list_suffix(t)
                self.line(f'for (long long __i = 0; __i < {c_name(it.name)}.len; ++__i) {{')
                self.indent += 1
                self.line(f'{elem} {c_name(node.var)} = poet_dyn_get_{sfx}(&{c_name(it.name)}, __i);')
                self.emit_block(node.body)
                self.indent -= 1
                self.line('}')
                return
            length = self._list_len_of(it.name, t)
            if length is None:
                # function parameter lists carry a runtime length (name_len)
                is_param = False
                if self.current_function is not None:
                    is_param = any(p.name == it.name for p in self.current_function.params)
                if is_param:
                    self.line(f'for (long long __i = 0; __i < {c_name(it.name)}_len; ++__i) {{')
                    self.indent += 1
                    self.line(f'{elem} {c_name(node.var)} = {c_name(it.name)}[__i];')
                    self.emit_block(node.body)
                    self.indent -= 1
                    self.line('}')
                    return
                raise PoetError(f"cannot determine the length of list '{it.name}'",
                                node.line, node.col, 'semantic')
            elem_ty = t.element if t.element is not None else INT
            elem = self.ty_c(elem_ty) if elem_ty.kind != 'Any' else 'long long'
            if length == 0:
                self.line(f'for (size_t __i = 0; __i < 0; ++__i) {{')
                self.indent += 1
                self.line(f'{elem} {c_name(node.var)} = 0; (void){c_name(node.var)};')
                self.emit_block(node.body)
                self.indent -= 1
                self.line('}')
                return
            self.line(f'for (size_t __i = 0; __i < {length}; ++__i) {{')
            self.indent += 1
            self.line(f'{elem} {c_name(node.var)} = {c_name(it.name)}[__i];')
            self.emit_block(node.body)
            self.indent -= 1
            self.line('}')
            return
        raise PoetError('unsupported for-in iterable', node.line, node.col, 'semantic')

    def emit_block(self, statements):
        for st in statements:
            self.emit_statement(st)

    # -- expressions --
    def _c_string_lit(self, s):
        return ('"' + (s.replace('\\', '\\\\').replace('"', '\\"')
                       .replace('\n', '\\n').replace('\t', '\\t').replace('\r', '\\r')) + '"')

    def _interp_c(self, node):
        """Codegen for InterpStr: literal parts as C string literals, holes
        via the same conversions the str() builtin uses (i128 -> decimal,
        double, bool, string passes through), joined with poet_str_concat."""
        acc = None
        for kind, part in node.parts:
            if kind == 'lit':
                c = self._c_string_lit(part)
            else:
                pc = self.expr_c(part)
                ty = getattr(part, '_ty', None)
                k = ty.kind if ty is not None else 'Int'
                if k == 'String':
                    c = pc
                elif k == 'Float':
                    c = f'poet_str_from_float({pc})'
                elif k == 'Bool':
                    c = f'poet_str_from_bool({pc})'
                else:
                    c = f'poet_str_from_i128({pc})'
            acc = c if acc is None else f'poet_str_concat({acc}, {c})'
        return acc

    def expr_c(self, node):
        if isinstance(node, IntLit):
            return f'{node.value}LL'
        if isinstance(node, FloatLit):
            s = str(node.value)
            return s if ('.' in s or 'e' in s or 'E' in s) else s + '.0'
        if isinstance(node, StrLit):
            return '"' + (node.value.replace('\\', '\\\\').replace('"', '\\"')
                          .replace('\n', '\\n').replace('\t', '\\t').replace('\r', '\\r')) + '"'
        if isinstance(node, BoolLit):
            return '1' if node.value else '0'
        if isinstance(node, Name):
            return c_name(node.name)
        if isinstance(node, StructInit):
            decl = self.a.structs.get(node.sname)
            parts = []
            for v in node.values:
                if v is None:
                    parts.append('0')
                else:
                    parts.append(self.expr_c(v))
            if decl is not None and len(parts) < len(decl.fields):
                parts.extend(['0'] * (len(decl.fields) - len(parts)))
            return f'(poet_s_{node.sname}){{ {", ".join(parts)} }}'
        if isinstance(node, Member):
            obj = self.expr_c(node.obj)
            return f'({obj}).{c_name(node.field)}'
        if isinstance(node, SpawnExpr):
            spawn_fn = getattr(node, '_spawn_fn', None)
            if spawn_fn is None:
                raise PoetError('spawn target lost at codegen',
                                node.line, node.col, 'semantic')
            return self._emit_spawn(spawn_fn, node)
        if isinstance(node, Index):
            base = self.expr_c(node.base)
            idx = self.expr_c(node.index)
            if isinstance(node.base, Call) and \
                    getattr(node.base, 'func', '') in ('pmap', 'pfilter', 'spawn', 'join'):
                kbt = getattr(node.base, '_ty', None)
                if kbt is not None and kbt.kind == 'List':
                    # the kernel returns a header struct by value: stage it
                    # in a temp, then bounds-check into its data pointer
                    self.temp_n += 1
                    ktmp = f'poet_ktmp_{self.temp_n}'
                    self.out.insert(
                        len(self.out),
                        f'    {self._list_c_type(kbt)} {ktmp} = {base};')
                    ek = self._elem_kind(kbt)
                    if ek == 'Float':
                        return f'poet_at_f({ktmp}.data, {idx}, ({ktmp}).len)'
                    if ek == 'String':
                        return f'poet_at_s({ktmp}.data, {idx}, ({ktmp}).len)'
                    return f'poet_at({ktmp}.data, {idx}, ({ktmp}).len)'
            if isinstance(node.base, Name):
                bt = getattr(node.base, '_ty', None)
                if bt is None or bt.kind != 'List':
                    decl = self.a.top_vars.get(node.base.name)
                    if decl is not None:
                        bt = getattr(decl, '_ty', None)
                if bt is not None and bt.kind == 'List' and self._is_dynamic_list(node.base.name):
                    sfx = self._list_suffix(bt)
                    return f'poet_dyn_get_{sfx}(&{base}, {idx})'
            else:
                bt = None
            ek = self._elem_kind(bt)
            length = self._indexable_len(node.base)
            if length is not None:
                if ek == 'Float':
                    return f'poet_at_f({base}, {idx}, {length}LL)'
                if ek == 'String':
                    return f'poet_at_s({base}, {idx}, {length}LL)'
                if ek == 'Struct':
                    return f'({base})[poet_checked_idx({idx}, {length}LL)]'
                return f'poet_at({base}, {idx}, {length}LL)'
            if isinstance(node.base, Name) and self.current_function is not None and \
                    any(p.name == node.base.name for p in self.current_function.params):
                if ek == 'Float':
                    return f'poet_at_f({base}, {idx}, {base}_len)'
                if ek == 'String':
                    return f'poet_at_s({base}, {idx}, {base}_len)'
                if ek == 'Struct':
                    return f'({base})[poet_checked_idx({idx}, {c_name(node.base.name)}_len)]'
                return f'poet_at({base}, {idx}, {base}_len)'
            return f'({base})[{idx}]'
        if isinstance(node, Unary):
            if node.op == '!':
                return f'(!({self.expr_c(node.operand)}))'
            return f'(-({self.expr_c(node.operand)}))'
        if isinstance(node, InterpStr):
            return self._interp_c(node)
        if isinstance(node, Binary):
            l = self.expr_c(node.left)
            r = self.expr_c(node.right)
            op = node.op
            if op == '+':
                bt = getattr(node, '_ty', None)
                lt = getattr(node.left, '_ty', None)
                if (bt is not None and bt.kind == 'String') or \
                        (lt is not None and lt.kind == 'String'):
                    return f'poet_str_concat({l}, {r})'
                return f'({l} + {r})'
            if op == '::':
                if isinstance(node.left, Index):
                    return self._index_assign_expr(node)
                if isinstance(node.left, Member):
                    return f'({self._member_lvalue(node.left)} = {r})'
                return f'({l} = {r})'
            if op in ('==', '!=', '<', '<=', '>', '>='):
                lt = getattr(node.left, '_ty', None)
                if lt is not None and lt.kind == 'String':
                    return f'(strcmp({l}, {r}) {op} 0)'
                return f'({l} {op} {r})'
            if op == '/':
                lt = getattr(node.left, '_ty', None)
                rt = getattr(node.right, '_ty', None)
                if (lt is not None and lt.kind == 'Float') or (rt is not None and rt.kind == 'Float'):
                    return f'poet_div_f({l}, {r})'
                return f'poet_div_ll({l}, {r})'
            if op == '%':
                return f'poet_mod_ll({l}, {r})'
            return f'({l} {op} {r})'
        if isinstance(node, Ternary):
            return f'({self.expr_c(node.cond)} ? {self.expr_c(node.then)} : {self.expr_c(node.else_)})'
        if isinstance(node, Call):
            args = [self.expr_c(a) for a in node.args]
            if node.func == 'log':
                return f'(poet_log_str({args[0]}))'
            if node.func == 'len':
                arg = node.args[0]
                t = getattr(arg, '_ty', None)
                if isinstance(arg, ListLit):
                    return f'{len(arg.items)}LL'
                if t is not None and t.kind == 'String':
                    return f'poet_str_len({args[0]})'
                if isinstance(arg, Name):
                    if t is not None and t.kind == 'List' and self._is_dynamic_list(arg.name):
                        return f'{c_name(arg.name)}.len'
                    length = self._list_len_of(arg.name, t)
                    if length is not None:
                        return f'{length}LL'
                    # param or unknown: header len
                    if t is not None and t.kind == 'List':
                        return f'({c_name(arg.name)}_len)'
                return f'(long long)(sizeof({args[0]}) / sizeof({args[0]}[0]))'
            if node.func in BUILTINS_MUTATORS:
                if node.func == 'push':
                    lt = getattr(node.args[0], '_ty')
                    sfx = self._list_suffix(lt)
                    return f'(poet_push_{sfx}(&{args[0]}, {args[1]}), (__int128)0)'
                if node.func == 'pop':
                    lt = getattr(node.args[0], '_ty')
                    sfx = self._list_suffix(lt)
                    return f'poet_pop_{sfx}(&{args[0]})'
                if node.func == 'insert':
                    lt = getattr(node.args[0], '_ty')
                    sfx = self._list_suffix(lt)
                    return f'(poet_insert_{sfx}(&{args[0]}, {args[1]}, {args[2]}), (__int128)0)'
                # remove
                lt = getattr(node.args[0], '_ty')
                sfx = self._list_suffix(lt)
                return f'poet_remove_{sfx}(&{args[0]}, {args[1]})'
            if node.func in MATH_BUILTINS:
                if node.func == 'abs':
                    t = getattr(node.args[0], '_ty', None) or INT
                    return f'poet_abs_{"f" if t.kind == "Float" else "i"}({args[0]})'
                if node.func in ('min', 'max'):
                    t0 = getattr(node.args[0], '_ty', None) or INT
                    t1 = getattr(node.args[1], '_ty', None) or INT
                    sfx = 'f' if (t0.kind == 'Float' or t1.kind == 'Float') else 'i'
                    return f'poet_{node.func}_{sfx}({args[0]}, {args[1]})'
                return f'poet_{node.func}_f({", ".join(args)})'
            if node.func == 'ok':
                return f'poet_ok({args[0]})'
            if node.func == 'fail':
                return f'poet_fail({args[0]})'
            if node.func == 'unwrap':
                return f'poet_res_unwrap({args[0]})'
            if node.func == 'is_ok':
                return f'poet_res_is_ok({args[0]})'
            if node.func == 'err_of':
                return f'poet_res_err({args[0]})'
            if node.func == 'find':
                return f'poet_str_find({args[0]}, {args[1]})'
            if node.func == 'slice':
                return f'poet_str_slice({args[0]}, {args[1]}, {args[2]})'
            if node.func == 'str':
                arg = node.args[0]
                t = getattr(arg, '_ty', None) or INT
                a0 = args[0]
                if t.kind == 'String':
                    return a0
                if t.kind == 'Float':
                    return f'poet_str_from_float({a0})'
                if t.kind == 'Bool':
                    return f'poet_str_from_bool({a0})'
                return f'poet_str_from_i128({a0})'
            if node.func == 'spawn':
                spawn_fn = getattr(node, '_spawn_fn', None)
                if spawn_fn is None:
                    raise PoetError('spawn target lost at codegen',
                                    node.line, node.col, 'semantic')
                return self._emit_spawn(spawn_fn, node)
            if node.func == 'join':
                rt = getattr(node, '_ty', None)
                if rt is not None and rt.kind == 'List':
                    sfx = self._list_suffix(rt)
                    return (f'(*(({self._list_c_type(rt)}*)'
                            f'poet_join_l({args[0]})))')
                if rt is not None and rt.kind == 'Float':
                    return f'poet_join_f({args[0]})'
                if rt is not None and rt.kind == 'String':
                    return f'poet_join_s({args[0]})'
                if rt is not None and rt.kind == 'Bool':
                    return f'poet_join_b({args[0]})'
                return f'poet_join_i({args[0]})'
            if node.func == 'pmap':
                lt = getattr(node.args[1], '_ty', None)
                sfx = self._list_suffix(lt) if lt is not None and lt.kind == 'List' else 'i'
                rt = getattr(node, '_ty', None)
                rsfx = self._list_suffix(rt) \
                    if rt is not None and rt.kind == 'List' else sfx
                fname = node.args[0].name \
                    if isinstance(node.args[0], Name) else ''
                self._pmap_fns.add(fname)
                # param lists arrive as (ptr, len); build a temp header
                a1 = node.args[1]
                if isinstance(a1, Name) and self.current_function is not None \
                        and any(p.name == a1.name
                                for p in self.current_function.params):
                    tmp = f'__pmap_arg_{c_name(a1.name)}'
                    elem_c = '__int128' if sfx == 'i' else \
                        ('double' if sfx == 'f' else 'const char*')
                    self.out.insert(
                        len(self.out),
                        f'    poet_l{sfx} {tmp} = '
                        f'{{ {c_name(a1.name)}_len, {c_name(a1.name)}_len, '
                        f'({elem_c}*){c_name(a1.name)} }};')
                    list_c = tmp
                elif isinstance(a1, ListLit):
                    list_c = self._listlit_temp(a1, lt)
                else:
                    list_c = args[1]
                return self._emit_pmap(fname, sfx, rsfx, list_c)
            if node.func == 'preduce':
                lt = getattr(node.args[1], '_ty', None)
                sfx = self._list_suffix(lt)
                fname = node.args[0].name \
                    if isinstance(node.args[0], Name) else ''
                self._preduce_fns.add(fname)
                a1 = node.args[1]
                list_c = self._listlit_temp(a1, lt) if isinstance(a1, ListLit) \
                    else args[1]
                return self._emit_preduce(fname, sfx, list_c)
            if node.func == 'pfilter':
                lt = getattr(node.args[1], '_ty', None)
                sfx = self._list_suffix(lt)
                fname = node.args[0].name \
                    if isinstance(node.args[0], Name) else ''
                self._pfilter_fns.add(fname)
                a1 = node.args[1]
                list_c = self._listlit_temp(a1, lt) if isinstance(a1, ListLit) \
                    else args[1]
                return self._emit_pfilter(fname, sfx, list_c)
            if node.func == 'range':
                raise PoetError('range() is only valid as a for-in iterable',
                                node.line, node.col, 'semantic')
            # call through a Func-typed variable/param
            callee = node.func_expr if node.func_expr is not None else None
            if isinstance(callee, Name):
                cty = getattr(callee, '_ty', None)
                if cty is not None and cty.kind == 'Func':
                    return f'(*{c_name(callee.name)})({", ".join(args)})'
            # list arguments expand to (pointer, length) parameter pair
            fn = self.a.functions.get(node.func)
            parts = []
            if fn is not None:
                for i, (a_node, a_c) in enumerate(zip(node.args, args)):
                    at = getattr(a_node, '_ty', None)
                    if at is not None and at.kind == 'List':
                        p_ty = fn.param_types[i] if i < len(fn.param_types) else None
                        if isinstance(a_node, ListLit):
                            # literal: build a local temp header
                            tmp = self._listlit_temp(a_node, at)
                            parts.append(f'{tmp}.data')
                            parts.append(f'{tmp}.len')
                        elif isinstance(a_node, Name) and p_ty is not None and \
                                p_ty.kind == 'List' and self._is_dynamic_list(a_node.name):
                            parts.append(f'{c_name(a_node.name)}.data')
                            parts.append(f'{c_name(a_node.name)}.len')
                        elif isinstance(a_node, Name):
                            length = self._list_len_of_expr(a_node, at)
                            parts.append(a_c)
                            parts.append(f'{length}LL' if length is not None else f'{c_name(a_node.name)}_len')
                        else:
                            parts.append(a_c)
                            parts.append('0LL')
                    else:
                        parts.append(a_c)
                cname = node.func.replace('.', '__') if '.' in node.func else node.func
                if getattr(fn, 'is_extern', False):
                    return f'poet_ext_{c_name(cname)}({", ".join(parts)})'
                return f'{c_name(cname)}({", ".join(parts)})'
            cname = node.func.replace('.', '__') if '.' in node.func else node.func
            fn2 = self.a.functions.get(node.func)
            if fn2 is not None and getattr(fn2, 'is_extern', False):
                return f'poet_ext_{c_name(cname)}({", ".join(args)})'
            return f'{c_name(cname)}({", ".join(args)})'

    def _emit_spawn(self, fn, node):
        # one spawn site: entry point + arg struct + spawn call. Tasks get
        # deep copies (scalar by value, lists as their own headers, strings
        # as immutable C pointers); the entry point calls the real function
        # and stores its result in the ret cell that join() reads.
        # Definitions are buffered and inserted at file scope before main.
        self.temp_n += 1
        n = self.temp_n
        entry = f'poet_spawn_entry_{n}'
        sname = f'poet_spawn_args_{n}'
        ret_cell = f'poet_spawned_ret_{n}'
        ret_c = self.c_return_type(fn)
        defs = []

        # arg struct definition
        defs.append('typedef struct {')
        for p, ty in zip(fn.params, fn.param_types):
            if ty is not None and ty.kind == 'List':
                sfx = self._list_suffix(ty)
                defs.append(f'    poet_l{sfx} {c_name(p.name)};')
            else:
                defs.append(f'    {self.ty_c(ty)} {c_name(p.name)};')
        defs.append(f'}} {sname};')
        # the handle join() reads; a static struct so the task can write
        # it as soon as it starts (no ordering race with the caller)
        defs.append(f'static poet_h {ret_cell};')

        # entry point: unpack args, call the real function, store the result
        defs.append(f'static void {entry}(void* arg_) {{')
        defs.append(f'    {sname}* a = ({sname}*)arg_;')
        call_parts = []
        for p, ty in zip(fn.params, fn.param_types):
            if ty is not None and ty.kind == 'List':
                call_parts.append(f'a->{c_name(p.name)}.data')
                call_parts.append(f'a->{c_name(p.name)}.len')
            else:
                call_parts.append(f'a->{c_name(p.name)}')
        call = f'{c_name(fn.name)}({", ".join(call_parts)})'
        if ret_c == 'void':
            defs.append(f'    {call};')
        else:
            rt = fn.return_ty
            if rt is not None and rt.kind == 'List':
                defs.append(f'    {self._list_c_type(rt)} r = {call};')
                sfx_r = self._list_suffix(rt)
                et_r = (f'poet_s_{sfx_r[3:]}' if sfx_r.startswith('st_')
                        else {'f': 'double', 's': 'const char*'}.get(sfx_r, '__int128'))
                if sfx_r == 's':
                    # string elements live in the task's scratch
                    defs.append(f'    poet_store_ret_ls(&{ret_cell}, &r);')
                elif sfx_r.startswith('st_') and self._struct_has_strings(sfx_r[3:]):
                    defs.append(f'    {self._list_c_type(rt)} rd = poet_deepcopy_{sfx_r}(&r);')
                    defs.append(f'    poet_store_ret_l(&{ret_cell}, &rd, '
                                f'sizeof({self._list_c_type(rt)}), sizeof({et_r}));')
                else:
                    defs.append(f'    poet_store_ret_l(&{ret_cell}, &r, '
                                f'sizeof({self._list_c_type(rt)}), sizeof({et_r}));')
            elif rt is not None and rt.kind == 'Float':
                defs.append(f'    {ret_c} r = {call};')
                defs.append(f'    poet_store_ret_f(&{ret_cell}, r);')
            elif rt is not None and rt.kind == 'Bool':
                defs.append(f'    {ret_c} r = {call};')
                defs.append(f'    poet_store_ret_b(&{ret_cell}, r);')
            elif rt is not None and rt.kind == 'String':
                defs.append(f'    {ret_c} r = {call};')
                defs.append(f'    poet_store_ret_s(&{ret_cell}, r);')
            else:
                defs.append(f'    {ret_c} r = {call};')
                defs.append(f'    poet_store_ret_i(&{ret_cell}, r);')
        defs.append('}')
        self._spawn_defs.extend(defs)
        self._spawn_defs.append('')

        # the spawn expression: a struct template filled with the argument
        # values, heap-copied for the task, ret cell returned
        parts = []
        for p, ty, a_node in zip(fn.params, fn.param_types, node.args):
            ac = self.expr_c(a_node)
            if ty is not None and ty.kind == 'List':
                sfx = self._list_suffix(ty)
                if isinstance(a_node, Name):
                    parts.append(f'.{c_name(p.name)} = poet_gcopy_{sfx}(&{ac})')
                else:
                    parts.append(f'.{c_name(p.name)} = {ac}')
            else:
                parts.append(f'.{c_name(p.name)} = {ac}')
        init = ', '.join(parts) if parts else '0'
        return (f'(poet_spawn_run(&{ret_cell}, {entry}, '
                f'poet_spawn_copy_args(&({sname}){{ {init} }}, '
                f'sizeof({sname}))), &{ret_cell})')

        # the spawn expression: a static template struct filled with the
        # argument values, heap-copied for the task, ret cell returned
        parts = []
        for p, ty, a_node in zip(fn.params, fn.param_types, node.args[1:]):
            ac = self.expr_c(a_node)
            if ty is not None and ty.kind == 'List':
                sfx = self._list_suffix(ty)
                if isinstance(a_node, Name):
                    parts.append(f'.{c_name(p.name)} = poet_gcopy_{sfx}(&{ac})')
                else:
                    parts.append(f'.{c_name(p.name)} = {ac}')
            else:
                parts.append(f'.{c_name(p.name)} = {ac}')
        init = ', '.join(parts) if parts else '0'
        return (f'(poet_spawn_run(&{ret_cell}, {entry}, '
                f'poet_spawn_copy_args(&({sname}){{ {init} }}, '
                f'sizeof({sname}))), &{ret_cell})')

    def _emit_pmap(self, fname, sfx, rsfx, list_c):
        # mixed element/return types: per-kernel kernel, emitted with the
        # adapters below (poet_pmap_mix_<name>)
        if fname in self._pmap_mixed:
            return (f'poet_pmap_mix_{c_name(fname)}((void(*)(void*))0, '
                    f'&{list_c}, poet_map_fn_{c_name(fname)})')

        # pmap(f, list): Int, Float and String kernels exist; other pairs
        # (Bool lists, struct lists) are rejected with a clear error.
        if sfx == 'i' and rsfx == 'i':
            return f'poet_pmap_ii((void(*)(void*))0, &{list_c}, ' \
                   f'poet_map_fn_{c_name(fname)})'
        if sfx == 'f' and rsfx == 'f':
            return f'poet_pmap_ff((void(*)(void*))0, &{list_c}, ' \
                   f'poet_map_fn_{c_name(fname)})'
        if sfx == 's' and rsfx == 's':
            return f'poet_pmap_ss((void(*)(void*))0, &{list_c}, ' \
                   f'poet_map_fn_{c_name(fname)})'
        if sfx.startswith('st_') and rsfx.startswith('st_'):
            st = sfx[3:]
            self._struct_kernels.add(sfx)
            return (f'poet_pmap_{sfx}((void(*)(void*))0, &{list_c}, ' \
                    f'poet_map_fn_{c_name(fname)})')
        raise PoetError(
            f'pmap() over a list of suffix {sfx!r} returning {rsfx!r} is '
            'not supported yet (Int, Float and String lists of matching '
            'pure functions)',
            None, None, None, 'semantic')

    def _emit_preduce(self, fname, sfx, list_c):
        # mixed accumulator/element types: per-kernel kernel, emitted with
        # the adapters below (poet_preduce_mix_<name>); the accumulator is
        # seeded with its type's zero (0, 0.0, \"\" or a zero struct)
        if fname in self._preduce_mixed:
            return (f'poet_preduce_mix_{c_name(fname)}('
                    f'poet_reduce_fn_{c_name(fname)}, &{list_c})')
        if sfx == 'i':
            return f'poet_preduce_ii(poet_reduce_fn_{c_name(fname)}, &{list_c})'
        if sfx == 'f':
            return f'poet_preduce_ff(poet_reduce_fn_{c_name(fname)}, &{list_c})'
        if sfx == 's':
            return f'poet_preduce_ss(poet_reduce_fn_{c_name(fname)}, &{list_c})'
        if sfx.startswith('st_'):
            self._struct_kernels.add(sfx)
            return f'poet_preduce_{sfx}(poet_reduce_fn_{c_name(fname)}, &{list_c})'
        raise PoetError(
            f'preduce() over a list of suffix {sfx!r} is not supported yet '
            '(Int, Float and String lists)',
            None, None, None, 'semantic')

    def _emit_pfilter(self, fname, sfx, list_c):
        """pfilter(f, list): keep elements where a pure Bool predicate holds.

        The result is a new list of the same element type, built by the
        worker thread and copied into the caller's list. Int, Float, String
        and struct kernels exist; Bool lists and struct fields of other
        exotic types are rejected with a clear error.
        """
        if sfx in ('i', 'f', 's') or sfx.startswith('st_'):
            return (f'poet_pfilter_{sfx}((void(*)(void*))0, &{list_c}, '
                    f'poet_filter_fn_{c_name(fname)})')
        raise PoetError(
            f'pfilter() over a list of suffix {sfx!r} is not supported '
            'yet (Int, Float, String and struct lists)',
            None, None, None, 'semantic')

    def _listlit_temp(self, lit, ty):
        """Emit a temp header for a list literal argument; returns the temp name."""
        suffix = self._list_suffix(ty)
        self.temp_n += 1
        tmp = f'__lit{self.temp_n}'
        elems = ', '.join(self.expr_c(it) for it in lit.items)
        n = self.temp_n
        self.out.insert(len(self.out) - 0, f'    poet_l{suffix} {tmp} = '
                        f'{{ {len(lit.items)}LL, {len(lit.items)}LL, (void*)0 }};')
        if suffix == 'f':
            self.out.append(f'    static const double __litdata{n}[] = {{ {elems} }};')
            self.out.append(f'    {tmp}.data = (double*)__litdata{n};')
        elif suffix == 's':
            self.out.append(f'    static const char* const __litdata{n}[] = {{ {elems} }};')
            self.out.append(f'    {tmp}.data = (const char**)__litdata{n};')
        elif suffix.startswith('st_'):
            et = f'poet_s_{suffix[3:]}'
            self.out.append(f'    static const {et} __litdata{n}[] = {{ {elems} }};')
            self.out.append(f'    {tmp}.data = ({et}*)__litdata{n};')
        else:
            self.out.append(f'    static const __int128 __litdata{n}[] = {{ {elems} }};')
            self.out.append(f'    {tmp}.data = (__int128*)__litdata{n};')
        return tmp


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

ABI_C_TYPES = {'Int': '__int128', 'Float': 'double', 'String': 'const char*',
                'Bool': 'int'}


def emit_abi_header(analyzer, path):
    """Generate the C header for --abi: one prototype per pub function.
    Parameters must carry annotations (f: x: Int > ...); the return type
    must be a scalar the host can spell."""
    protos = []
    for name, fn in analyzer.functions.items():
        if getattr(fn, 'is_extern', False):
            continue
        if not getattr(fn.node, 'pub', False):
            continue
        rt = fn.return_ty
        if rt is None or rt.kind not in ABI_C_TYPES:
            raise PoetError(
                f"ABI function '{name}' has no fixed scalar return type"
                + ('' if rt is None else f' (got {rt})'),
                fn.node.line, fn.node.col, 'semantic')
        ps = []
        for i, p in enumerate(fn.params):
            pt = fn.param_types[i] if i < len(fn.param_types) else None
            if pt is None or pt.kind not in ABI_C_TYPES:
                raise PoetError(
                    f"ABI function '{name}' parameter '{p.name}' has no fixed type; "
                    f'annotate it ({name}: {p.name}: Int > ... >)',
                    fn.node.line, fn.node.col, 'semantic')
            ps.append(ABI_C_TYPES[pt.kind])
        if not ps:
            ps = ['void']
        protos.append(f'{ABI_C_TYPES[rt.kind]} {c_name(name)}({", ".join(ps)});')
    base = os.path.splitext(os.path.basename(path))[0]
    guard = 'POET_ABI_' + re.sub(r'[^A-Za-z0-9]', '_', base).upper()
    lines = [
        f'/* Generated by Poet from {os.path.basename(path)}. Do not edit. */',
        f'#ifndef {guard}',
        f'#define {guard}',
        '',
        '/* Poet C ABI.',
        '   Int is a 128-bit integer: the host must be 64-bit gcc/clang.',
        '   Returned strings live in Poet arena memory: valid until poet_reset().',
        '   Call poet_run() once first if the program has top-level statements. */',
        '',
        '#ifdef __cplusplus',
        'extern "C" {',
        '#endif',
        '',
        'typedef __int128 poet_int;',
        '',
    ]
    lines.extend(protos)
    lines += ['', '#ifdef __cplusplus', '}', '#endif', '',
              f'#endif  /* {guard} */', '']
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description='Poet compiler (Poet -> C)')
    parser.add_argument('command', choices=['compile', 'run', 'check'], nargs='?', default='compile')
    parser.add_argument('file', help='path to the .poet file')
    parser.add_argument('--classpath', default='',
                        help=f'extra import directories, separated by {os.pathsep}')
    parser.add_argument('-o', '--output', default=None, help='output executable')
    parser.add_argument('--run', action='store_true', help='run after building')
    parser.add_argument('--keep-c', action='store_true', help='keep the generated C file')
    parser.add_argument('--abi', action='store_true',
                        help='emit a C header (.h) for the pub functions and build an object file')
    parser.add_argument('--no-threads', action='store_true',
                        help='build with -DPOET_NO_THREADS (single-threaded runtime, e.g. WASM)')
    args = parser.parse_args()

    classpath = [d for d in args.classpath.split(os.pathsep) if d]
    path = os.path.abspath(args.file)
    if not os.path.isfile(path):
        print(f'error: file not found: {path}', file=sys.stderr)
        sys.exit(2)

    try:
        with open(path, 'rb') as fh:
            src = _read_text(fh)
        set_current_source(path, src)
        program = Parser(lex(src, path), path).parse()
        analyzer = Analyzer(path, classpath)
        program = analyzer.resolve_imports(program, set(), [])
        program = analyzer.analyze(program)
        if args.command == 'check':
            sys.exit(0)
        c_src = Codegen(analyzer, path).emit(program)
        abi_header = emit_abi_header(analyzer, path) if args.abi else None
    except PoetError as e:
        if e.file is None:
            e.file = path
            if e.line is not None and e.col is None:
                e.col = 1
        print(str(e), file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(f'error[internal]: {type(e).__name__}: {e}', file=sys.stderr)
        sys.exit(2)

    out_exe = args.output or (os.path.splitext(path)[0] + '.exe')
    c_file = os.path.splitext(path)[0] + '.c'
    with open(c_file, 'w', encoding='utf-8') as fh:
        fh.write(c_src)
    if not args.keep_c:
        pass  # the C file is the build artifact; --keep-c is a no-op now

    cc = os.environ.get('CC', 'clang')
    # POET_CFLAGS lets the fuzz harness build with sanitizers
    # (-fsanitize=address,undefined) without changing the CLI surface.
    extra = os.environ.get('POET_CFLAGS', '').split()
    if args.no_threads:
        extra.append('-DPOET_NO_THREADS')
    if args.abi:
        out_obj = os.path.splitext(path)[0] + '.o'
        header_path = os.path.splitext(path)[0] + '.h'
        with open(header_path, 'w', encoding='utf-8') as fh:
            fh.write(abi_header)
        cmd = [cc, '-DPOET_NO_MAIN', '-c', c_file, '-o', out_obj] + extra
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print(f'error[cc]: {cc} failed:', file=sys.stderr)
            print(result.stderr, file=sys.stderr)
            sys.exit(2)
        print(f'abi: wrote {header_path}, {c_file}, {out_obj}')
        sys.exit(0)
    cmd = [cc, c_file, '-o', out_exe] + extra
    if os.name != 'nt':
        # gcc does not link libm by default (sqrt/exp/pow/...); pthread
        # lives in libc on modern glibc but -pthread keeps older ones happy
        cmd += ['-lm', '-pthread']
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(f'error[cc]: {cc} failed:', file=sys.stderr)
        print(result.stderr, file=sys.stderr)
        sys.exit(2)

    if args.run or args.command == 'run':
        run_result = subprocess.run([os.path.abspath(out_exe)], capture_output=True, text=True)
        sys.stdout.write(run_result.stdout)
        sys.stderr.write(run_result.stderr)
        sys.exit(run_result.returncode)
    sys.exit(0)


if __name__ == '__main__':
    main()
