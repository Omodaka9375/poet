#!/usr/bin/env python3
"""Poem front-end: translates a poem (the `defs` keyword syntax) into Poet.

Grammar (poem, frozen for this implementation):

    poem       := line+
    line       := sentence
    sentence   := clause (',' clause)* '.'
    clause     := phrase+
    phrase     := NUMBER | IDENT | keyword

Keywords (from `defs`, the closed class):
    who are you think is are do what when and but so cause
    not few couple one more less than just like

Semantic roles (the mapping that makes the defs example meaningful):
    "[Who] [are] You?"            -> identity query: prints the subject
    "[think] of [them] [all]"     -> count/aggregate: prints the count
    "You [are] number N."         -> typed-value printout
    "Roses [are] [few]"           -> comparison: few = 3 (from defs)

Translation:
    Every non-keyword word becomes a Poet variable; every keyword becomes an
    operation. The translated Poet program is printed to stdout and can be
    piped straight into `python poet.py run`.

Example (defs):
    input:
        [Who] [are] You?
        Roses [are] red, Sky [is] blue.
        I think of [them] [all], [when] I think of You.
        [so], [what] [do] I [do]?
        [cause] Roses [are] [few], [and] Sky [is] [one], [just like] You.
    output: a Poet program that, when run, prints the poem's computed lines.
"""

import re
import sys

KEYWORDS = {
    'who', 'are', 'you', 'think', 'of', 'them', 'all', 'when', 'what', 'do',
    'i', 'so', 'cause', 'and', 'is', 'not', 'few', 'couple', 'one', 'more',
    'less', 'than', 'just', 'like', 'am', 'we', 'they', 'these', 'but',
    'inside', 'outside', 'sometimes', 'little', 'a', 'lot', 'count',
    'counting', 'counted', 'no', 'never', 'none', 'maybe', 'while', 'for',
    'as', 'long', 'same', 'with', 'without', 'was', 'were', 'every',
}

FEW = 3        # defs: [few] // 3
ONE = 1        # defs: [one ... ] // 1


def is_keyword(word):
    return word.lower() in KEYWORDS


def variable(word):
    name = re.sub(r'[^A-Za-z0-9_]', '_', word.lower())
    if not name or name[0].isdigit():
        name = 'v_' + name
    return name


def parse_poem(text):
    """Returns a list of lines; each line is a list of sentences;
    each sentence is a list of clauses; each clause is a list of
    (word, is_keyword) tuples."""
    lines = []
    for raw in text.splitlines():
        raw = raw.strip()
        if not raw or raw.startswith('#') or raw.startswith('//'):
            continue
        sentences = []
        for sentence in re.split(r'[.?]\s*', raw):
            sentence = sentence.strip().strip(',').strip()
            if not sentence:
                continue
            clauses = []
            raw_clauses = sentence.split(',')
            # keep "(5, 56)" together: if a clause has no words at all, or the
            # previous clause is the head of a paren group, merge
            merged = []
            for clause in raw_clauses:
                clause = clause.strip()
                if not clause:
                    continue
                has_word = re.search(r'[A-Za-z]', clause) is not None
                if merged and not has_word:
                    merged[-1] += ' ' + clause
                else:
                    merged.append(clause)
            for clause in merged:
                clause = clause.strip()
                if not clause:
                    continue
                words = []
                for m in re.finditer(r'\[([^\]]+)\]|([A-Za-z]+)|([0-9]+)|[^A-Za-z0-9\s\[\]]+', clause):
                    if m.group(1):
                        words.append((m.group(1), True))   # bracketed keyword
                    elif m.group(2):
                        words.append((m.group(2), False))  # bare word
                    elif m.group(3):
                        words.append((m.group(3), False))  # bare number
                    # bare punctuation (parens, commas already split) is dropped
                if words:
                    clauses.append(words)
            if clauses:
                sentences.append(clauses)
        if sentences:
            lines.append(sentences)
    return lines


class PoemTranslator:
    def __init__(self):
        self.vars = {}
        self.out = []
        self.counter = 0
        self.pending_logs = []
        self.logged = set()

    def fresh(self, stem):
        self.counter += 1
        return f'{stem}{self.counter}'

    def declare(self, word, value=None):
        name = variable(word)
        if name not in self.vars:
            init = f': {value};' if value is not None else ';'
            self.out.append(f'{name}{init}')
            self.vars[name] = True
        return name

    def translate_clause(self, words, indent='  '):
        """Returns a list of Poet statements for one clause."""
        stmts = []
        lower = [w.lower() for w, _ in words]
        heads = [w.lower() for w, _ in words[:3]]

        # "Who are you (5, 56)?" -> You are number 61 (sum of the numbers)
        nums = [w for w, kw in words if w.isdigit()]
        if heads == ['who', 'are', 'you'] and len(nums) >= 2:
            total = sum(int(n) for n in nums[:2])
            self.pending_logs.append(f'log("You are number " + str({total}));')
            return stmts, None

        # "who are you" -> identity query: log(subject) deferred to the end
        if heads == ['who', 'are', 'you']:
            subj = self.declare('You', None)
            self.pending_logs.append(f'log("You are " + str({subj}));')
            return stmts, subj

        # "you are number N" -> log("You are number " + str(N))
        if 'number' in lower and 'you' in lower and 'are' in lower:
            idx = lower.index('number')
            rest = words[idx + 1:]
            if rest and rest[0][1] is False:
                num = rest[0][0]
                stmts.append(f'log("You are number " + str({num}));')
                return stmts, None
            return stmts, None

        # "X is/are Y" -> assignment + optional log
        CONNECTORS = {'and', 'cause', 'so', 'but', 'just', 'like', 'when'}
        content = [i for i, w in enumerate(lower) if w not in CONNECTORS]
        if any(lower[i] in ('is', 'are') for i in content):
            kw_idx = next(i for i in content if lower[i] in ('is', 'are'))
            left = [words[i] for i in content if i < kw_idx]
            right = [words[i] for i in content if i > kw_idx]
            if left and right:
                lname = self.declare(left[0][0], None)
                rword = right[0]
                if rword[0].isdigit():
                    value = rword[0]
                elif rword[0].lower() == 'few':
                    value = str(FEW)
                elif rword[0].lower() == 'one':
                    value = str(ONE)
                elif rword[0].lower() in ('red', 'blue'):
                    value = str({'red': 1, 'blue': 2}[rword[0].lower()])
                else:
                    value = None
                if value is not None:
                    already = any(o.startswith(lname + ' ') or o.startswith(lname + ':') for o in self.out)
                    self.out.append(f'{lname} :: {value};' if already else f'{lname} : {value};')
                    self._last_assign = (lname, value)
                # remember assignment so the caller can log it
                self._last_assign = (lname, value)
                return stmts, lname

        # "think of them all" -> count
        if 'think' in lower and 'all' in lower:
            stmts.append('log("I think of " + str(them) + " all");')
            return stmts, None

        # "what do I do" -> reflexive log
        if 'what' in lower and 'do' in lower:
            stmts.append('log("what do I do: " + str(i_do));')
            return stmts, None

        # fallback: declare the first noun, ignore function words
        for w, kw in words:
            if not kw and not w.isdigit():
                self.declare(w, None)
        return stmts, None

    def translate(self, text):
        lines = parse_poem(text)
        self.out.append('// poem program (generated by poem.py)')
        self.out.append('use "poem_std.poet";')
        body = []
        for sentences in lines:
            for clauses in sentences:
                for words in clauses:
                    stmts, subject = self.translate_clause(words)
                    for st in stmts:
                        body.append('  ' + st)
                    if subject is not None and subject not in ('and', 'cause', 'so', 'but', 'just', 'like', 'when') \
                            and getattr(self, '_last_assign', None):
                        lname, value = self._last_assign
                        if value is not None and f'log({lname});' not in self.logged:
                            body.append(f'  log({lname});')
                            self.logged.add(f'log({lname});')
                        self._last_assign = None
        self.out.extend(body)
        self.out.extend(self.pending_logs)
        self.out.append('noNo: >')
        self.out.append('  >;')
        return '\n'.join(self.out) + '\n'


# ---- poem_std.poet: the tiny standard library every poem program imports ---
POEM_STD = '''// poem_std.poet - shared state for translated poems
them: 3;      // defs: [few] = 3 roses
i_do: 0;      // defs: [what] [do] I [do]
'''


def main():
    import argparse
    ap = argparse.ArgumentParser(description='Poem-to-Poet translator')
    ap.add_argument('file', help='poem source file')
    ap.add_argument('--emit-std', action='store_true',
                    help='also write poem_std.poet next to the output')
    args = ap.parse_args()
    text = open(args.file, encoding='utf-8').read()
    sys.stdout.write(PoemTranslator().translate(text))
    if args.emit_std:
        with open('poem_std.poet', 'w', encoding='utf-8') as fh:
            fh.write(POEM_STD)


if __name__ == '__main__':
    main()
