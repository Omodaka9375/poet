"""One-off: enumerate every PoetError raise site in poet.py (message + kind).

Used while assigning stable diagnostic codes; keep out of the compiler path.
"""
import collections
import re
import sys

src = open('poet.py', encoding='utf-8').read()
lines = src.split('\n')

# raise PoetError( ... ) possibly multi-line, kind='...'
sites = []
kinds = collections.Counter()
for i, line in enumerate(lines):
    if 'PoetError(' in line:
        blob = line
        j = i
        while blob.count('(') > blob.count(')') and j + 1 < len(lines) and j - i < 6:
            j += 1
            blob += ' ' + lines[j]
        m = re.search(r"kind='([a-z_]+)'", blob)
        kind = m.group(1) if m else 'semantic'
        kinds[kind] += 1
        sites.append((i + 1, kind, blob.strip()[:120]))

for ln, kind, txt in sites:
    print(f'{ln:5} {kind:10} {txt}')
print('---- kinds ----')
for k, v in kinds.most_common():
    print(f'{v:4} {k}')
print('---- total sites:', len(sites))
print('kind defaults not shown for calls relying on the parameter default.')
