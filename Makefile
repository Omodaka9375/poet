# Poet build file.
# CC defaults to clang: on this machine g++ is the GNU Arm Embedded
# cross-compiler (arm-none-eabi) and cannot build native executables.
# clang 22.1.7 (x86_64-pc-windows-msvc) is the native toolchain here.
# Override with `make CC=g++` if you have a native g++.

CC ?= clang
PYTHON ?= python

POET = $(PYTHON) poet.py
POEM = $(PYTHON) poem.py

EXAMPLES := examples/hello.poet examples/fib.poet examples/fib100.poet \
            examples/factorial.poet examples/consts.poet examples/lists.poet \
            examples/index.poet examples/strings.poet examples/strtest.poet \
            examples/imports.poet examples/constref.poet

.PHONY: all test verify poem clean run

all: $(EXAMPLES:.poet=.exe)

%.exe: %.poet poet.py
	$(POET) --classpath lib $< -o $@

test: verify

verify:
	$(PYTHON) tests/run_tests.py

poem: examples/poem_out.poet
	$(POET) --classpath lib run examples/poem_out.poet

examples/poem_out.poet: examples/poem.poem poem.py
	$(POEM) examples/poem.poem --emit-std > $@
	$(POEM) examples/poem.poem --emit-std > poem_std.poet.tmp
	$(PYTHON) -c "import shutil; shutil.move('poem_std.poet.tmp', 'poem_std.poet')"

run: examples/hello.exe
	./examples/hello.exe

clean:
	$(PYTHON) -c "import glob, os; [os.remove(f) for f in glob.glob('examples/*.exe') + glob.glob('examples/*.c') + glob.glob('*.c') + glob.glob('*.exe') if os.path.isfile(f)]"
