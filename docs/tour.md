# Language tour

Every snippet here is a runnable example from the repo - the outputs
shown are the golden-test outputs. Start with
[quick start](quickstart.md) if you have not installed anything yet.

[Home](index.md) | [Quick start](quickstart.md) | [Parallel](parallel.md) | [Embedding](embedding.md)

## Variables and types

A declaration is `name: value;`; a re-assignment is `name :: value;`.
There is no type keyword - the type comes from the value, and the
compiler pins the C type.

```text
x: 3;
y: x * 1.5;
log(y);            // 4.5  (Int * Float promotes to Float)
```

Integers are 128-bit native C integers, floats are doubles, strings are
immutable values. Booleans are `true` / `false`.

## Constants

```text
const z: 2 * 3;
pure add: a, b >
  a + b;
>;
x: add(z, 10);
log(x);            // 16
```

A `const` is evaluated at compile time and must depend only on other
constants (cycles and non-constant dependencies are compile errors).

A `name!: value;` declaration is a *static* list: fixed-size, no
reallocation.

## Functions

```text
dist: a, b >
  dx: a.x - b.x;
  dy: a.y - b.y;
  dx*dx + dy*dy;
>;
```

The last bare expression is the return value; an explicit `return`
works too. `pure` functions (no global reads, no effects) can run
inside parallel kernels.

Functions are values:

```text
twice: x > x * 2; >;
thrice: x > x * 3; >;
apply: f, v > f(v); >;

log(apply(twice, 5));    // 10
log(apply(thrice, 5));   // 15
```

## Control flow

```text
if (x == 1) >
  log("one");
> elif (x == 2) >
  log("two");
> else >
  log("many");
>;
```

The ternary form is an expression: `if (cond, a : b)`.

```text
switch (n) {
case 1: >
  log("hit 1");
>;
case 5: >
  log("hit 5");
>;
};
```

Loops: `for: i in range(0, n)`, `for: v in list`, and `while (cond)`,
with `break` and `continue`:

```text
for: i in range(0, 10) >
  if (i == 3) >
    break;
  >;
  log(i);
>;
```

## Lists

Literals, indexing, and the dynamic operations:

```text
nums: (3, 1, 4, 1, 5);
total: 0;
for: n in nums >
  total :: total + n;
>;
log(total);        // 14
log(len(nums));    // 5
```

```text
nums: ();
log(len(nums));          // 0
push(nums, 10);
push(nums, 20);
insert(nums, 1, 15);     // 10, 15, 20
v: pop(nums);            // 20
r: remove(nums, 0);      // 10
```

Lists are values: `copy: nums;` is an independent copy. An out-of-range
index is a checked runtime error, not a segfault. Lists can hold any
element type - including structs (see [parallel](parallel.md) for
struct kernels).

## Strings

```text
s: "Hello World";
log(len(s));             // 11
log(find(s, "World"));   // 6
log(find(s, "nope"));    // -1
log(slice(s, 0, 5));     // Hello
log(s == "Hello World"); // true
log("apple" < "banana"); // true
```

Interpolation is a literal with `{holes}` - expressions included:

```text
name: "World";
n: 42;
log("Hello {name}!");
log("the answer is {n} items");
log("{n + 8}!");
// Hello World!
// the answer is 42 items
// 50!
```

## Structs

```text
point: struct { x, y };
p: point { 3, 4 };
log(p.x);          // 3
p.x :: 7;
log(p.x);          // 7
q: p;              // independent copy
q.x :: 99;
log(p.x);          // 7   (unchanged)
log(q.x);          // 99
```

Field types are inferred from the literals that initialize them, so a
struct with a string field works without annotations:

```text
rec: struct { name, score };
r: rec { "ana", 91 };
log(r.name);       // ana
```

## Results

Functions that can fail return a result; callers branch on it:

```text
divide: a, b >
  if (b == 0, fail("divide by zero") : ok(a / b));
>;

r: divide(10, 2);
if (is_ok(r)) >
  log(unwrap(r));
> else >
  log(err_of(r));
>;

r2: divide(1, 0);
// is_ok(r2) is false, err_of(r2) is "divide by zero"
```

## Modules

```text
use "math.poet";
log(square(9));    // 81
```

Module files are plain Poet (`lib/math.poet` holds `square`), searched
next to the importer and via `--classpath .`. Namespaced imports keep
their own scope - only `pub` names are visible to the importer:

```text
use "shapes.poet" as sh;
log(sh.square(7));    // 49
```

Names with C keywords or
hyphens are fine: the compiler mangles all symbols safely.

## Custom names

Identifiers may collide with C keywords or contain hyphens - the
compiler renames at emission:

```text
double: 2;
default: 1;
point: struct { signed, default };
p: point { 3, 5 };
p.default :: p.default + 1;
```

Next: [parallel kernels](parallel.md) - the part Poet exists for.
