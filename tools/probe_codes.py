"""Debug helper (not part of the compiler): run every diagnostics conformance
case and print the code the compiler actually emitted, so the code table can
be tuned against real messages.

Run:  python tools/probe_codes.py
"""
import os
import re
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'tests'))
from diag_cases import CASES  # noqa: E402

work = os.path.join(ROOT, 'build', 'probe')
shutil.rmtree(work, ignore_errors=True)
os.makedirs(work)
pat = re.compile(r'\[(P\d{4})\]')

for code, src, extra in CASES:
    for f in list(os.listdir(work)):
        os.remove(os.path.join(work, f))
    main = os.path.join(work, 'case.poet')
    open(main, 'w', encoding='utf-8').write(src)
    for fname, content in extra.items():
        open(os.path.join(work, fname), 'w', encoding='utf-8').write(content)
    r = subprocess.run([sys.executable, os.path.join(ROOT, 'poet.py'), 'compile', main],
                       capture_output=True, text=True)
    got = pat.findall(r.stderr)
    flag = 'ok  ' if got == [code] else 'DIFF'
    note = '' if got == [code] else (r.stderr.strip().replace('\n', ' | ')[:170] or 'NO ERROR')
    print(f'{flag} want={code} got={got} {note}')
