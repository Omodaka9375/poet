# __Poet__
 ### Turing complete programming language for, well poets...

A small compiled language: portable C output, no GC, race-free
parallelism proven at compile time

## Features

- A.F.A.P compilation and run-time _(as-fast-as-possible)_

- Cyclic dependency graph _(computing constants and normal variables)_

- No GC


- 'Const' consistency _(all members of 'const ref' become constant)_

  - This guaranties that function won't modify the object


- Context-free language _(early parser in o(n^1))_

  - Recursive descent parser - LL(1) level


- A small compiler for the language that outputs C code.

  - A makefile to run the C code through g++


- Java style compilation _(classpath based imports)_

 - e.g. `javac --classpath "." Main.java`


- Optional function purity.

- N.A.I interpreter a.k.a. _not-always-interpreting_

 - Baked in routine functions (for speed)


- Free function declaration

 - FTW!


- Dependencies clean and local

 - Spaghetti is avoided. No header files!


- Simple and automated unit tests

- Structural type system
  - Local inference for variables

  - Global inference for functions

- Sane error logging and exception handling

 - Low-level error catching with meaning


- Lastly we want defaults variables without type decl. so:

### Variable/type declaration:


   `var: value;`
```
x;                   - This is allowed in noNo, we have structural types
x:10;                - noNo has meta type that is versatile
y:"Hello World";
```
Collection type:
```
d:();                - Default initialized array/list with random values
d:(a, b, ..n );
```
Variable assignment:
```
c:();
d:(a, b, c);
c :: d;
```
Variable as type:
```
c:();
d:(a, b, c);
d x:();
d::x;
c::x;

```
### Function declaration
Function prototype:
`f: x >> x;`

```
f: >>;              - f is void and returns void
f: x >>;            - f has arguments, returns void
f: x >> y;          - f has arguments, returns value or another f
```
 - Void example:
```
a:15;
f:>                 - has no parameters and returns nothing
  a::16;
>;
f();                - Call f void
```
 - Return argument example:
```
f:>                 - has no parameters and returns string.
c: "Hello" + "World Again!";
>c;
log(f());          - Call f and log return
```
 - Take and return arguments example:
```
f:x>                     - takes a string parameters and returns string.
c: "Hello" + x;
>c;
log(f("World Again Again"));
```

- Statically typed (but looks as dynamic syntax)
```
factorial: x >
if ( x<=1, 1 : x * factorial(x-1) );
>;
log(factorial(x));
```
- Deterministic memory ownership notation:
```
 myVar!: 1.3224; - no destructors!
```
- No reserved keywords! This is completely legit:
```
 if: "no reserved keywords";
```
- "Hello World" example in __noNo__:
```
f:>
 a:"Hello World";
 log(a);
>;
 f();             - empty function call
```
- More examples:

  - Compute Fibonacci sequence:
```
fib: n >
 a: 0;
 b: 1;
 for: i in range(0, n) >
      temp: a;
      a: b;
      b: temp + b;
      >;
> a;
 log(fib(56));
```
  - Display the first 100 Fibonacci numbers:
  ```
for: c in range(0, 100) >
    log(fib(c));
>;
```

## Class declaration
```
class:{
for: c in range(0, 100) >
  if
    log(fib(c));
    >;
}
```

### Program entry point

This is where out program starts

```
noNo:>                - This is ours 'main()' function execution
.....
>;
```

### And coding style tests

Explain what these tests test and why

```
Give an example
```

## Deployment

Add additional notes about how to deploy this on a live system

## Built With

* [Atom](http://www.dropwizard.io/1.0.2/docs/) - The text editor used
* [Markdown](https://maven.apache.org/) - Markdown language

## Contributing

Please read [CONTRIBUTING.md](https://gist.github.com/) for details on our code of conduct, and the process for submitting pull requests to us.

## Versioning

We use [SemVer](http://semver.org/) for versioning. For the versions available, see the [tags on this repository](https://github.com/your/project/tags).

## Author

* **Branislav Djalic** - *Initial work* - [devspawn](https://github.com)

See also the list of [contributors](https://github.com/your/project/contributors) who participated in this project.

## License

This project is licensed under the MIT License - see the [LICENSE.md](LICENSE.md) file for details

## Acknowledgments

* Hat tip to anyone who's code was used
* Inspiration
* etc
