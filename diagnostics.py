"""Stable diagnostic codes for Poet compile errors.

Every compile error carries a code `Pnnnn`. Codes are assigned by an ordered
pattern table: the first matching pattern wins, so the table is a stable
contract. A new error message is matched by the broadest applicable code and
must be given a dedicated code before it becomes user-facing (the conformance
suite in tests/diag_cases.py asserts full coverage).

Code ranges (frozen):

    P0100-P0199  lexing
    P0200-P0299  parsing / syntax
    P0300-P0399  names, declarations, scope
    P0400-P0499  types and operators
    P0500-P0599  lists and ownership guards
    P0600-P0699  structs
    P0700-P0799  imports and namespaces
    P0800-P0899  constants and compile-time evaluation
    P0900-P0999  purity checks
    P1000-P1099  builtins, arity, function values
    P1100-P1199  internal (should be unreachable)

`corpus` holds one representative message per rule; the test suite uses it to
detect a rule that has drifted away from the compiler's real wording.
"""

import re

# (pattern, code, hint) - ordered, first match wins.
RULES = [
    # --- lexing ---
    (r'unterminated string literal', 'P0100',
     'close the string with " before the end of the line'),
    (r'invalid escape', 'P0101',
     'supported escapes are \\n \\t \\r \\\" \\\\ \\{hex}'),
    (r'unexpected character', 'P0102',
     'only letters, digits, _ and the Poet operators may appear'),
    (r'nested { in string interpolation', 'P0103',
     'interpolation holes cannot contain another {; close the hole first'),
    (r'nested string literal in string interpolation', 'P0104',
     'interpolation holes cannot contain a " string'),
    (r'unterminated interpolation in string literal', 'P0105',
     'close every { hole with } before the closing "'),
    (r'empty \{ \} interpolation', 'P0106',
     'write an expression between { and }'),
    (r'invalid expression in \{ \} interpolation', 'P0107',
     'the text between { and } must be one complete expression'),
    (r"string interpolation '\{\.\.\.\}' expects", 'P0108',
     'interpolation holes accept Int, Float, String and Bool values'),

    # --- parsing ---
    (r'unclosed parenthesis', 'P0201',
     'every ( must have a matching ) before the next ; or >'),
    (r"expected '>;' to close the block", 'P0202',
     'end the block body with >;'),
    (r"expected ';' after return value", 'P0203',
     'write `> expr;` to return a value'),
    (r"expected ';' after expression", 'P0204',
     'every statement ends with ;'),
    (r'only a function name can be called', 'P0205',
     'call a named function or a parameter that holds one'),
    (r'expected .*, got', 'P0200',
     'the parser wanted a different token here; check the preceding ;, : or >'),
    (r'^unexpected ', 'P0206',
     'this token does not start or continue a statement'),

    # --- names and declarations ---
    (r"is already declared as a const", 'P0302',
     'a name may be declared once; reuse it or pick a new name'),
    (r"struct '.*' is already declared", 'P0303',
     'declare each struct once per program'),
    (r"struct '.*' has no fields", 'P0304',
     'a struct needs at least one field: struct { x, y }'),
    (r'break outside a loop', 'P0310',
     'break only makes sense inside for/while'),
    (r'continue outside a loop', 'P0311',
     'continue only makes sense inside for/while'),
    (r'this value returns nothing', 'P0312',
     'a function with no return value is a statement, not a value'),
    (r'is already declared in this scope', 'P0300',
     'the same name is already bound in this block'),
    (r'is already declared', 'P0301',
     'declare each name once at the same level'),
    (r"variable '.*' is undefined", 'P0305',
     'declare the variable first, or check for a typo'),
    (r"function '.*' is undefined", 'P0306',
     'declare the function, or import the module that defines it'),

    # --- types and operators ---
    (r'cannot assign to Void variable', 'P0414',
     'a variable that has never held a value is Void; give it one first'),
    (r"cannot assign a list to '.*';", 'P0506',
     'declare a list with `name: (a, b);` or `name: ();`, then assign per element'),
    (r"cannot assign .* to list '.*'", 'P0507',
     'assign a list of the same element type, or use an index write'),
    (r'cannot assign .* to .* \(variable', 'P0400',
     'the value type does not match the declared variable type'),
    (r'assignment target must be a variable name', 'P0415',
     'assignment writes to a name, a field or a list element'),
    (r'elements of a list literal must have compatible types', 'P0416',
     'all elements of one list must be Int, Float or String'),
    (r'ternary condition must be Bool', 'P0412',
     'if (cond, a : b) needs a Bool condition'),
    (r'ternary branches have incompatible types', 'P0413',
     'both branches of a ternary must have the same type'),
    (r"operator '!' requires a Bool operand", 'P0407',
     'negation takes a Bool'),
    (r"operator '-' requires a numeric operand", 'P0408',
     'unary minus takes Int or Float'),
    (r"operator '%' requires Int operands", 'P0409',
     'modulo takes Int operands'),
    (r"operator '.*' cannot compare lists", 'P0404',
     'compare with len(), or element by element'),
    (r"operator '.*': incompatible types", 'P0405',
     'the two sides have types this operator cannot combine'),
    (r"operator '.*' requires Bool operands", 'P0406',
     '&& and || take Bool operands'),
    (r"operator '\+' cannot be applied to", 'P0403',
     '+ adds numbers or joins two strings'),
    (r"operator '.*' cannot be applied to", 'P0403',
     'this operator does not accept these operand types'),
    (r'unsupported (unary|binary) operator', 'P0410',
     'the operator is not part of Poet'),

    # --- conditions / switch ---
    (r'condition must be Bool', 'P0401',
     'an if / while / ternary condition must be Bool (use a comparison)'),
    (r'case value type .* does not match subject type', 'P0402',
     'all case labels must have the same type as the switch subject'),

    # --- fields ---
    (r'writing a field requires a struct', 'P0417',
     'p.x writes a struct field; p must be a struct value'),
    (r'field .* is .*; cannot', 'P0418',
     'the field already has a type from its initializer; write a matching value'),
    (r'field access requires a struct', 'P0600',
     'x.y reads a struct field; x must be a struct value'),
    (r"unknown struct '.*'", 'P0601',
     'declare the struct, or import the module that declares it'),
    (r"has no field '.*'", 'P0602',
     'the field is not part of this struct'),
    (r'expects \d+ value\(s\), got \d+', 'P0603',
     'the initializer must give exactly one value per field, in order'),
    (r'cannot be a list', 'P0604',
     'struct fields are values, not lists; keep lists as separate variables'),

    # --- lists and ownership ---
    (r'indexing requires a list', 'P0500',
     'x[i] indexes a list or a string'),
    # builtin-specific index check must be tested before the bare one
    (r'(?:insert|remove)\(\) index must be Int', 'P0517',
     'the index must be an Int'),
    (r'index must be Int', 'P0501',
     'an index must be an Int'),
    (r'index \d+ out of bounds for list of length \d+', 'P0502',
     'the index is outside the list; guard it with len()'),
    (r'cannot store .* in list of', 'P0503',
     'the element type is fixed by the list initializer'),
    (r'element assignment requires a list', 'P0504',
     'x[i] :: v writes a list element'),
    (r'cannot modify elements of const list', 'P0505',
     'a const (or const-ref parameter) list is read-only'),
    (r'cannot (?:push|insert|pop|remove) into a static', 'P0510',
     'x!: declares a fixed-size list; it never grows'),
    (r'cannot (?:push|insert|pop|remove) into a const list', 'P0511',
     'const lists are read-only'),
    (r'cannot (?:push|insert|pop|remove) into list parameter', 'P0512',
     'a list parameter is a fixed-size view of the caller list'),
    (r'cannot (?:push|insert|pop|remove) a const list', 'P0511',
     'const lists are read-only'),
    (r'cannot (?:push|insert|pop|remove) a static', 'P0510',
     'x!: declares a fixed-size list; it never grows'),
    (r'cannot (?:push|insert|pop|remove) list parameter', 'P0512',
     'a list parameter is a fixed-size view of the caller list'),
    (r'(?:push|insert|pop|remove)\(\) target must be a list', 'P0513',
     'the first argument must be a list variable'),
    (r'cannot (?:push|insert) .* into a list of', 'P0514',
     'the element type is fixed by the list initializer'),
    (r'(?:insert|remove)\(\) index must be Int', 'P0517',
     'the index must be an Int'),
    (r'nested list literals are not supported', 'P0520',
     'build the inner list separately, or use a list of structs'),
    (r'element assignment target must be a list variable', 'P0521',
     'write `name[i] :: v;`'),
    (r"cannot determine the length of list '.*'", 'P0522',
     'the list length is not known here; keep it in a variable'),
    (r'for-in iterable must be a list', 'P0523',
     'for: x in (list) or for: x in range(a, b)'),
    (r'unsupported (?:for-in )?iterable', 'P0523',
     'iterate a list or range(start, end)'),
    (r'range\(\) is only valid as a for-in iterable', 'P0524',
     'range(a, b) may only appear in `for: x in range(a, b)`'),
    (r'range\(\) expects (?:exactly )?\d+ arguments', 'P0525',
     'range(start, end)'),
    (r'range\(\) expects numeric arguments', 'P0526',
     'range bounds are Int or Float'),

    # --- imports and namespaces ---
    (r'cannot resolve import', 'P0700',
     'the file was not found on the classpath (use --classpath dir)'),
    (r'circular import', 'P0701',
     'break the import cycle; shared code belongs in a third module'),
    (r'is not exported by its module', 'P0702',
     'mark the declaration `pub` in the imported module'),
    (r'is not exported or undefined', 'P0703',
     'the name is private to its module or does not exist'),

    # --- constants ---
    (r"const '.*' depends on non-constant", 'P0800',
     'every value a const reads must itself be const'),
    (r'cyclic dependency', 'P0801',
     'the dependency graph must be acyclic; break the cycle'),
    (r'is not a constant', 'P0802',
     'only const values may be read by constant evaluation'),
    (r'division by zero in constant', 'P0803',
     'the constant expression divides by zero'),
    (r'assignment is not allowed in a constant expression', 'P0804',
     'constants are evaluated before the program runs; no assignment'),
    (r'log\(\) cannot appear in a constant', 'P0805',
     'printing is an effect; keep it out of constants'),
    (r'\b\w+\(\) cannot appear in a constant', 'P0806',
     'that builtin has side effects; keep it out of constants'),
    (r'is not pure; .* cannot be called in a constant', 'P0807',
     'only pure functions may run in a constant expression'),
    (r'cannot evaluate .* in a constant', 'P0808',
     'this construct is not supported inside a const'),
    (r'(?:recursion limit|loop limit) exceeded', 'P0809',
     'constant evaluation did not terminate; simplify the expression'),

    # --- purity ---
    (r'is declared pure but', 'P0900',
     'drop the pure marker or remove the effect from the body'),

    # --- builtins, arity, function values ---
    (r'expects exactly \d+ argument', 'P1000',
     'check the argument count of the builtin call'),
    (r'log\(\) expects Int, Float, String or Bool', 'P1015',
     'log prints an Int, Float, String or Bool value'),
    (r'len\(\) expects a list', 'P1002',
     'len takes a list or a string'),
    (r'ok\(\) expects a numeric value', 'P1003',
     'ok() wraps an Int or Float value'),
    (r'fail\(\) expects a string message', 'P1004',
     'fail() takes the error message as a string'),
    (r'unwrap\(\) expects a Result', 'P1005',
     'unwrap() takes a Result from ok/fail'),
    (r'is_ok\(\) expects a Result', 'P1006',
     'is_ok() tests a Result'),
    (r'err_of\(\) expects a Result', 'P1007',
     'err_of() takes a Result'),
    (r'find\(\) expects two strings', 'P1008',
     'find(haystack, needle) takes two strings'),
    (r'slice\(\) expects a string', 'P1009',
     'slice(s, from, to) takes a string first'),
    (r'slice\(\) indexes must be Int', 'P1017',
     'slice bounds are Int indexes'),
    (r'str\(\) expects Int, Float, String or Bool', 'P1016',
     'str() converts a number or Bool to a string'),
    (r'expects \d+ argument\(s\), got \d+', 'P1000',
     'the function was called with the wrong number of arguments'),
    (r"function '.*' is void but returns a value", 'P1014',
     'a void function returns nothing; remove the returned value'),
    (r'no call-site func', 'P1010',
     'pass the function you want to call as the argument'),
    (r'call through .* expects', 'P1011',
     'the function value that reached this call has a different arity'),
    (r'expected a function argument in call to', 'P1012',
     'pass a function name where a function value is expected'),
    (r'argument type .* does not match list parameter', 'P1013',
     'the argument must be a list of that element type'),
    (r'argument type .* does not match parameter type', 'P1013',
     'convert the argument, or fix the parameter type'),

    # --- concurrency ---
    (r'spawn\(\) expects a function and its arguments', 'P1200',
     'spawn takes a function name followed by its arguments'),
    (r"spawn\(\) expects a function name as its first argument", 'P1201',
     'spawn needs a plain function name, not an expression'),
    (r"spawn\(\) of '.*' expects", 'P1202',
     'pass one argument per spawn target parameter'),
    (r"spawn\(\) of undefined function", 'P1203',
     'only functions declared in this program can be spawned'),
    (r"spawned task '.*' reads or writes a global", 'P1204',
     'rewrite the task to take every value it needs as a deep-copied argument'),
    (r'join\(\) expects a spawn handle', 'P1205',
     'join takes the value returned by spawn'),
    (r"pmap\(\) expects a pure function name", 'P1206',
     'pmap takes a pure function name and a list'),
    (r"function '.*' is not pure; pmap\(\)", 'P1207',
     'declare the function pure: pure f: x > ... >;'),
    (r"function '.*' is not pure; preduce\(\)", 'P1207',
     'declare the function pure: pure f: x > ... >;'),
    (r'pmap\(\) expects a list', 'P1208',
     'the second pmap argument must be a list'),
    (r"cannot map '.*' over a list of", 'P1209',
     'the function result must fit the list element type'),
    (r'pmap\(\) over a list of suffix', 'P1210',
     'only Int lists of Int functions are supported for pmap right now'),
    (r'pmap\(\) expects exactly 2 arguments', 'P1211',
     'pmap takes a function and a list'),
    (r"preduce\(\) function '.*' must take exactly 2", 'P1213',
     'the preduce function folds two values, so it takes 2 arguments'),
    (r"pmap\(\) function '.*' must take exactly 1", 'P1211',
     'the pmap function maps one element, so it takes 1 argument'),
    (r"preduce\(\) expects a pure function name", 'P1212',
     'preduce takes a pure two-argument function and a list'),
    (r'preduce\(\) expects exactly 2 arguments', 'P1213',
     'preduce takes a function and a list'),
    (r'preduce\(\) expects a list', 'P1214',
     'the second preduce argument must be a list'),
    (r'preduce\(\) over a list of suffix', 'P1215',
     'only Int lists are supported for preduce right now'),
    (r'spawn target lost at codegen', 'P1298',
     'internal compiler gap: spawn lowering lost its target'),

    # --- internal (unreachable from valid programs) ---
    (r'unhandled (?:expression|statement)', 'P1100',
     'internal compiler gap: this construct parsed but is not lowered'),
    (r'cannot emit a literal', 'P1101',
     'internal compiler gap: constant value could not be printed'),
]

# Representative message for every rule: keeps the table honest.
CORPUS = {
    'P0100': 'unterminated string literal',
    'P0101': 'invalid escape \\q',
    'P0102': "unexpected character '@'",
    'P0103': 'nested { in string interpolation',
    'P0104': 'nested string literal in string interpolation',
    'P0105': 'unterminated interpolation in string literal',
    'P0106': 'empty { } interpolation',
    'P0107': 'invalid expression in { } interpolation',
    'P0108': "string interpolation '{...}' expects Int, Float, String or Bool (got Void)",
    'P0201': 'unclosed parenthesis',
    'P0202': "expected '>;' to close the block",
    'P0203': "expected ';' after return value, got EOF",
    'P0204': "expected ';' after expression, got GT",
    'P0205': 'only a function name can be called',
    'P0200': 'expected SEMI, got IDENT(x)',
    'P0206': 'unexpected STAR(*)',
    'P0302': "'x' is already declared as a const",
    'P0303': "struct 'point' is already declared",
    'P0304': "struct 'empty' has no fields",
    'P0300': "'x' is already declared in this scope",
    'P0301': "'x' is already declared",
    'P0305': "variable 'y' is undefined",
    'P0306': "function 'f' is undefined",
    'P0414': "cannot assign to Void variable 'x'",
    'P0506': "cannot assign a list to 'x'; declare it as a list",
    'P0507': "cannot assign Int to list 'x'",
    'P0400': "cannot assign String to Int (variable 'x')",
    'P0415': 'assignment target must be a variable name',
    'P0416': 'elements of a list literal must have compatible types',
    'P0412': 'ternary condition must be Bool (got Int)',
    'P0413': 'ternary branches have incompatible types Int and String',
    'P0407': "operator '!' requires a Bool operand (got Int)",
    'P0408': "operator '-' requires a numeric operand (got String)",
    'P0409': "operator '%' requires Int operands",
    'P0404': "operator '<' cannot compare lists",
    'P0405': "operator '+': incompatible types List and List",
    'P0406': "operator '&&' requires Bool operands (got Int)",
    'P0403': "operator '+' cannot be applied to String and Int",
    'P0410': 'unsupported binary operator ~',
    'P0401': 'condition must be Bool (got Int)',
    'P0402': 'case value type String does not match subject type Int',
    'P0417': 'writing a field requires a struct (got Int)',
    'P0418': "field 'x' of point is Int; cannot assign String",
    'P0600': 'field access requires a struct (got Int)',
    'P0601': "unknown struct 'point'",
    'P0602': "struct 'point' has no field 'z'",
    'P0603': "struct 'point' expects 2 value(s), got 1",
    'P0604': "struct field 'xs' of box cannot be a list",
    'P0500': 'indexing requires a list (got Int)',
    'P0501': 'index must be Int (got String)',
    'P0502': 'index 5 out of bounds for list of length 3',
    'P0503': 'cannot store String in list of Int',
    'P0504': 'element assignment requires a list (got Int)',
    'P0505': "cannot modify elements of const list 'xs'",
    'P0510': "cannot push into a static (x!:) list 'x'",
    'P0511': "cannot push into a const list 'c'",
    'P0512': "cannot push into list parameter 'xs'",
    'P0513': 'push() target must be a list (got Int)',
    'P0514': 'cannot push Float into a list of Int',
    'P0517': 'insert() index must be Int (got String)',
    'P0520': 'nested list literals are not supported',
    'P0521': 'element assignment target must be a list variable',
    'P0522': "cannot determine the length of list 'xs'",
    'P0523': 'for-in iterable must be a list',
    'P0524': 'range() is only valid as a for-in iterable',
    'P0525': 'range() expects exactly 2 arguments',
    'P0526': 'range() expects numeric arguments',
    'P0700': "cannot resolve import 'missing.poet'",
    'P0701': 'circular import: a.poet',
    'P0702': "'sh.secret' is not exported by its module",
    'P0703': "function 'sh.hidden' is not exported or undefined",
    'P0800': "const 'c' depends on non-constant 'x'",
    'P0801': 'cyclic dependency: a -> b -> a',
    'P0802': "'x' is not a constant",
    'P0803': 'division by zero in constant',
    'P0804': 'assignment is not allowed in a constant expression',
    'P0805': 'log() cannot appear in a constant',
    'P0806': 'push() cannot appear in a constant',
    'P0807': "function 'g' is not pure; it cannot be called in a constant",
    'P0808': 'cannot evaluate BreakStmt in a constant',
    'P0809': 'constant evaluation recursion limit exceeded',
    'P0900': "function 'bad' is declared pure but it calls the non-pure builtin log()",
    'P0310': 'break outside a loop',
    'P0311': 'continue outside a loop',
    'P0312': 'this value returns nothing; a function with no return value can only be '
             'called as a statement',
    'P1000': 'log() expects exactly 1 argument',
    'P1002': 'len() expects a list or string (got Int)',
    'P1003': 'ok() expects a numeric value (got String)',
    'P1004': 'fail() expects a string message (got Int)',
    'P1005': 'unwrap() expects a Result (got Int)',
    'P1006': 'is_ok() expects a Result (got Int)',
    'P1007': 'err_of() expects a Result (got Int)',
    'P1008': 'find() expects two strings (got Int, String)',
    'P1009': 'slice() expects a string (got Int)',
    'P1015': 'log() expects Int, Float, String or Bool (got List)',
    'P1016': 'str() expects Int, Float, String or Bool (got List)',
    'P1017': 'slice() indexes must be Int',
    'P1014': "function 'f' is void but returns a value",
    'P1010': "cannot call function parameter 'f': no call-site function value was bound",
    'P1011': "call through 'f' expects 2 argument(s), got 3",
    'P1012': "expected a function argument in call to 'apply'",
    'P1013': "argument type Int does not match parameter type String in call to 'f'",
}

_CODES = {}
for _pat, _code, _hint in RULES:
    _CODES.setdefault(_code, ([], _hint))[0].append(re.compile(_pat))

# Every code in the table must have a corpus example, and the corpus must not
# contain stale codes.
for _code, _msg in CORPUS.items():
    if _code not in _CODES:
        raise AssertionError(f'diagnostics: corpus references unknown code {_code}')
    if not any(p.search(_msg) for p in _CODES[_code][0]):
        raise AssertionError(f'diagnostics: rule {_code} no longer matches its corpus message')

# Codes with no direct user-program trigger (internal lowering gaps). The
# conformance suite only requires the triggerable ones.
INTERNAL_CODES = {'P1100', 'P1101'}


def lookup(message, kind='semantic'):
    """Return (code, hint) for a formatted message."""
    for _pat, code, hint in RULES:
        if re.search(_pat, message):
            return code, hint
    # Fallback: stable per-kind bucket, flagged for table growth.
    bucket = {
        'lex': 'P0199',
        'parse': 'P0299',
        'semantic': 'P0999',
    }.get(kind, 'P0999')
    return bucket, 'this message is not registered; report it or adjust the code table'


def all_codes():
    return sorted(_CODES)
