# Poet build file.
# CC defaults to clang: on this machine g++ is the GNU Arm Embedded
# cross-compiler (arm-none-eabi) and cannot build native executables.
# clang 22.1.7 (x86_64-pc-windows-msvc) is the native toolchain here.
# Override with `make CC=g++` if you have a native g++.

CC ?= clang
PYTHON ?= python

POET = $(PYTHON) poet.py

EXAMPLES := examples/hello.poet examples/fib.poet examples/factorial.poet \
            examples/consts.poet examples/lists.poet examples/strings.poet \
            examples/imports.poet

.PHONY: all test verify clean run

all: $(EXAMPLES:.poet=.exe)

%.exe: %.poet poet.py
	$(POET) --classpath lib $< -o $@

test: verify

verify:
	$(PYTHON) tests/run_tests.py

run: examples/hello.exe
	./examples/hello.exe

clean:
	-$(RM) examples\*.exe examples\*.c lib\*.c lib\*.exe 2>NUL & exit /b 0
