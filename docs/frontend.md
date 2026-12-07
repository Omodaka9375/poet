# The poem front-end

`poem.py` translates a keyword-poetry syntax into Poet. Words in
`[brackets]` are the program - each expands to a definition in
`poem_std.poet` (emitted alongside with `--emit-std`). The rest is
comment: the poem itself.

[Home](index.md)

```text
[Who] [are] You?

Roses [are] red,
Sky [is] blue.
I think of [them] [all],
[when] I think of You.

[so], [what] [do] I [do]?
[cause] Roses [are] [few],
[and] Sky [is] [one],
[just like] You.
```

Full source: [examples/poem.poem](https://github.com/Omodaka9375/poet/blob/master/examples/poem.poem).

## Running it

```text
python poem.py examples/poem.poem --emit-std > poem_out.poet
python poet.py --classpath . run poem_out.poet
3
1
I think of 3 all
what do I do: 0
You are 0
```

## Why it exists

`poem_std.poet` holds the definitions the brackets expand to - plain
Poet functions and data, inspectable and editable. The front-end is a
demonstration that Poet's module system is enough to host another
surface syntax in userland: the translator is 200 lines, emits Poet,
and needs no compiler changes.

Any bracketed keyword maps to whatever the standard library defines -
a variable, a function call, an assignment. Change the library, change
the language.
