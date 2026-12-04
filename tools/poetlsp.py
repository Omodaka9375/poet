"""Minimal Poet language server (stdio LSP).

Supports: initialize/shutdown, didOpen/didChange (publishDiagnostics with
P-codes), textDocument/definition, textDocument/hover. Name resolution is
single-file / by-declaration-name, which is all the language's flat module
model needs. No completion, no refs, no formatting edits yet (the formatter
is a separate tool).

Run:  python tools/poetlsp.py            # then speak LSP over stdio
Editor wiring (VS Code / any LSP client):
    command: ["python", "<repo>/tools/poetlsp.py"],
    fileTypes: ["poet"]
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from poet import (lex, Parser, Analyzer, PoetError, FuncDecl, VarDecl,  # noqa
                  ConstDecl, StructDecl, Name, Call)

# textDocument sync: full, we re-analyze the whole buffer each change.


def _read_message():
    headers = {}
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        if line in (b'\r\n', b'\n'):
            break
        k, _, v = line.partition(b':')
        headers[k.decode().strip().lower()] = v.decode().strip()
    n = int(headers.get('content-length', 0))
    body = sys.stdin.buffer.read(n)
    return json.loads(body.decode('utf-8'))


def _send(obj):
    data = json.dumps(obj).encode('utf-8')
    sys.stdin.buffer.flush()
    sys.stdout.buffer.write(b'Content-Length: ' + str(len(data)).encode() +
                            b'\r\n\r\n' + data)
    sys.stdout.buffer.flush()


def _result(rid, result):
    _send({'jsonrpc': '2.0', 'id': rid, 'result': result})


def _notify(method, params):
    _send({'jsonrpc': '2.0', 'method': method, 'params': params})


def uri_to_path(uri):
    if uri.startswith('file://'):
        p = uri[7:]
        if len(p) > 2 and p[0] == '/':   # windows /c:/...
            p = p[1:]
            p = p.replace('/', os.sep)
            if len(p) > 2 and p[1] == ':':
                p = p[0].upper() + p[1:]
        return p
    return uri


class Server:
    def __init__(self):
        self.docs = {}   # uri -> text

    def analyze(self, uri):
        src = self.docs.get(uri)
        if src is None:
            return None, []
        path = uri_to_path(uri)
        program = Parser(lex(src, path), path).parse()
        analyzer = Analyzer(path, [])
        program = analyzer.resolve_imports(program, set(), [])
        program = analyzer.analyze(program)
        return analyzer, program

    def analyze_or_none(self, uri):
        try:
            return self.analyze(uri)
        except PoetError as e:
            return None, (e,)
        except Exception as e:            # never crash the server
            return None, (f'internal: {type(e).__name__}: {e}',)

    def publish(self, uri):
        src = self.docs.get(uri)
        if src is None:
            return
        path = uri_to_path(uri)
        diags = []
        try:
            program = Parser(lex(src, path), path).parse()
            analyzer = Analyzer(path, [])
            program = analyzer.resolve_imports(program, set(), [])
            analyzer.analyze(program)
        except PoetError as e:
            d = {'range': _range_of(e.line or 1, e.col or 1, src),
                 'severity': 1,
                 'source': 'poet',
                 'code': getattr(e, 'code', ''),
                 'message': f'[{getattr(e, "code", "")}] {e.message}'}
            if getattr(e, 'hint', ''):
                d['message'] += ' - ' + e.hint
            diags.append(d)
        except Exception as e:
            diags.append({'range': _range_of(1, 1, src), 'severity': 1,
                          'source': 'poet', 'code': 'P1100',
                          'message': f'internal: {type(e).__name__}: {e}'})
        _notify('textDocument/publishDiagnostics',
                {'uri': uri, 'diagnostics': diags})

    def at(self, uri, line, col):
        """Return (word_ok, name, analyzer_or_None, program) for the ident.

        Navigation must work even when the file has an error, so the program
        tree comes from a parse (which succeeds for type/semantic errors that
        the Analyzer raises later). The analyzer is used only to enrich hover.
        """
        src = self.docs.get(uri, '')
        ok, name = _word_at(src, line, col)
        analyzer = program = None
        try:
            program = Parser(lex(src, uri_to_path(uri)), uri_to_path(uri)).parse()
        except Exception:
            pass
        try:
            analyzer, _ = self.analyze(uri)
        except Exception:
            analyzer = None
            if program is None:
                try:
                    program = Parser(lex(src, uri_to_path(uri)),
                                     uri_to_path(uri)).parse()
                except Exception:
                    program = []
        return (ok, name), analyzer, program

    def definition(self, uri, line, col):
        word, analyzer, program = self.at(uri, line, col)
        if not word[0] or not program:
            return None
        for node in program:
            if isinstance(node, (FuncDecl, ConstDecl, StructDecl, VarDecl)):
                name = getattr(node, 'name', '')
                if name == word[1]:
                    rng = {'start': {'line': node.line - 1, 'character': max(
                        0, node.col - 1)},
                        'end': {'line': node.line - 1,
                                'character': max(0, node.col - 1) + len(name)}}
                    return {'uri': uri, 'range': rng}
        return None

    def hover(self, uri, line, col):
        word, analyzer, program = self.at(uri, line, col)
        if not word[0]:
            return None
        text = None
        for node in program or []:
            if isinstance(node, FuncDecl) and node.name == word[1]:
                params = ', '.join(p.name for p in node.params)
                fn = analyzer.functions.get(node.name) if analyzer else None
                ret = _ty_str(getattr(fn, 'return_ty', None)) if fn else '?'
                purity = 'pure ' if node.pure else ''
                text = f'```poet\n{purity}{node.name}: {params} > ... >;  # -> {ret}\n```'
                break
            if isinstance(node, ConstDecl) and node.name == word[1]:
                text = f'```poet\nconst {node.name}\n```'
                break
            if isinstance(node, StructDecl) and node.name == word[1]:
                text = ('```poet\nstruct ' + node.name + ' { ' +
                        ', '.join(node.fields) + ' }\n```')
                break
            if isinstance(node, VarDecl) and node.name == word[1]:
                t = _ty_str(getattr(node, '_ty', None))
                text = f'```poet\n{node.name}: {t};\n```'
                break
        if text is None:
            text = word[1]
        return {'contents': {'kind': 'markdown', 'value': text},
                'range': _range_of(line + 1, col + 1, self.docs.get(uri, ''))}


def _ty_str(t):
    if t is None:
        return 'Void'
    return str(t)


def _word_at(src, line, col):
    lines = src.splitlines()
    if line < 0 or line >= len(lines):
        return False, ''
    l = lines[line]
    if col < 0 or col >= len(l):
        return False, ''
    if not (l[col].isalnum() or l[col] == '_'):
        return False, ''
    a = col
    while a > 0 and (l[a - 1].isalnum() or l[a - 1] == '_'):
        a -= 1
    b = col
    while b < len(l) and (l[b].isalnum() or l[b] == '_'):
        b += 1
    return True, l[a:b]


def _range_of(line, col, src):
    lines = src.splitlines()
    length = 1
    if 0 < line <= len(lines):
        l = lines[line - 1]
        if col - 1 < len(l):
            length = max(1, _word_at(src, line - 1, col - 1)[1].__len__() or 1)
    return {'start': {'line': line - 1, 'character': max(0, col - 1)},
            'end': {'line': line - 1, 'character': max(0, col - 1) + length}}


def main():
    srv = Server()
    while True:
        msg = _read_message()
        if msg is None:
            break
        method = msg.get('method')
        rid = msg.get('id')
        params = msg.get('params', {})
        if method == 'initialize':
            _result(rid, {'capabilities': {
                'textDocumentSync': 1,
                'definitionProvider': True,
                'hoverProvider': True}})
        elif method == 'shutdown':
            _result(rid, None)
        elif method == 'exit':
            break
        elif method == 'textDocument/didOpen':
            d = params['textDocument']
            srv.docs[d['uri']] = d['text']
            srv.publish(d['uri'])
        elif method == 'textDocument/didChange':
            uri = params['textDocument']['uri']
            # full sync (capabilities 1 = Full)
            for e in params.get('contentChanges', []):
                srv.docs[uri] = e['text']
            srv.publish(uri)
        elif method == 'textDocument/didClose':
            srv.docs.pop(params['textDocument']['uri'], None)
            _notify('textDocument/publishDiagnostics',
                    {'uri': params['textDocument']['uri'], 'diagnostics': []})
        elif method == 'textDocument/definition':
            p = params['textDocument']['uri'], \
                params['position']['line'], params['position']['character']
            loc = srv.definition(*p)
            _result(rid, {'uri': p[0], 'range': loc['range']} if loc else None)
        elif method == 'textDocument/hover':
            uri = params['textDocument']['uri']
            pos = params['position']
            _result(rid, srv.hover(uri, pos['line'], pos['character']))
        elif rid is not None:
            _result(rid, None)


if __name__ == '__main__':
    main()
