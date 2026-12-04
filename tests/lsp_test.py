"""Smoke test for tools/poetlsp.py: drives the server over stdio with a tiny
client, checks diagnostics, definition, and hover. Run: python tests/lsp_test.py
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def enc(obj):
    data = json.dumps(obj).encode()
    return b'Content-Length: ' + str(len(data)).encode() + b'\r\n\r\n' + data


class Client:
    def __init__(self, proc):
        self.p = proc

    def send(self, obj):
        self.p.stdin.write(enc(obj))
        self.p.stdin.flush()

    def recv(self):
        headers = {}
        while True:
            line = self.p.stdout.readline()
            if not line:
                return None
            if line in (b'\r\n', b'\n'):
                break
            k, _, v = line.partition(b':')
            headers[k.decode().strip().lower()] = v.decode().strip()
        n = int(headers.get('content-length', 0))
        return json.loads(self.p.stdout.read(n).decode())


def main():
    src = 'fib: n >\n  if (n < 2) >\n    n;\n  >;\n  fib(n - 1) + fib(n - 2);\n>;\nlog(fib(10));\nbad: "x" + 1;\n'
    uri = 'file:///nope.smoke.poet'
    proc = subprocess.Popen([sys.executable, os.path.join(ROOT, 'tools', 'poetlsp.py')],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    c = Client(proc)
    c.send({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}})
    r = c.recv()
    assert r['result']['capabilities']['definitionProvider'], r
    c.send({'jsonrpc': '2.0', 'method': 'textDocument/didOpen',
            'params': {'textDocument': {'uri': uri, 'languageId': 'poet',
                                        'version': 1, 'text': src}}})
    # notification arrives (may be first or after the next response)
    d = None
    for _ in range(2):
        m = c.recv()
        if m and m.get('method') == 'textDocument/publishDiagnostics':
            d = m['params']['diagnostics']
            break
        # else: response to our next call will come; but we didn't send one.
    # ensure diagnostics got published with the P-code for the type error
    got_codes = [x.get('code', '') for x in (d or [])]
    assert any(str(c).startswith('P') for c in got_codes), got_codes
    # definition: 'fib' inside log(fib(10)); -> line 6, char 5
    c.send({'jsonrpc': '2.0', 'id': 2, 'method': 'textDocument/definition',
            'params': {'textDocument': {'uri': uri},
                       'position': {'line': 6, 'character': 5}}})
    while True:
        m = c.recv()
        if m and 'id' in m:
            break
    assert m['result'], 'no definition result'
    assert m['result']['range']['start']['line'] == 0, m['result']
    # hover on the function name (line 0, char 1)
    c.send({'jsonrpc': '2.0', 'id': 3, 'method': 'textDocument/hover',
            'params': {'textDocument': {'uri': uri},
                       'position': {'line': 0, 'character': 1}}})
    while True:
        m = c.recv()
        if m and 'id' in m:
            break
    val = m['result']['contents']['value']
    assert 'fib' in val, val
    c.send({'jsonrpc': '2.0', 'id': 9, 'method': 'shutdown'})
    c.send({'jsonrpc': '2.0', 'method': 'exit'})
    proc.terminate()
    print('PASS poetlsp smoke')


if __name__ == '__main__':
    main()
