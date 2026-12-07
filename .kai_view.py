import re

src = open('poet.py', encoding='utf-8').read()
for m in re.finditer(r'poet_dyn_get_', src):
    ln = src[:m.start()].count(chr(10)) + 1
    l = src.splitlines()[ln - 1]
    if 'def ' in l or 'dyn_get_' in l and ('f{' in l or 'f"' in l):
        print(ln, l[:110])
