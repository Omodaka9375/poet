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
            examples/imports.poet examples/constref.poet \
            examples/struct1.poet examples/strings2.poet examples/loops.poet \
            examples/elif1.poet examples/fnval.poet examples/mapfilter.poet \
            examples/result.poet examples/cnames.poet examples/ns.poet \
            examples/dynlist.poet examples/globals.poet \
            examples/threads1.poet examples/threads2.poet \\
            examples/threads3.poet examples/threads3b.poet \\
            examples/threads4.poet examples/threads5.poet

.PHONY: all test verify poem clean run fuzz fuzz-san bench fmt

# Fuzz batch size for the acceptance run (see tools/fuzz.py).
FUZZN ?= 1000

all: $(EXAMPLES:.poet=.exe)

%.exe: %.poet poet.py
	$(POET) --classpath lib $< -o $@

test: verify

verify:
	$(PYTHON) tests/run_tests.py
	$(PYTHON) tools/check_codes.py
	$(PYTHON) tests/diag_cases.py
	$(PYTHON) tests/assign_cases.py
	$(PYTHON) tests/fmt_test.py
	$(PYTHON) tests/lsp_test.py

poem: examples/poem_out.poet
	$(POET) --classpath lib run examples/poem_out.poet

examples/poem_out.poet: examples/poem.poem poem.py
	$(POEM) examples/poem.poem --emit-std > $@
	$(POEM) examples/poem.poem --emit-std > poem_std.poet.tmp
	$(PYTHON) -c "import shutil; shutil.move('poem_std.poet.tmp', 'poem_std.poet')"

run: examples/hello.exe
	./examples/hello.exe

# Fuzz harness. `fuzz` is the acceptance path on this host; the toolchain here
# has no usable compiler-rt, so tools/fuzz.py detects that and skips
# sanitizers itself instead of crashing with a missing-DLL dialog.
# `make fuzz-san FUZZN=...` requests ASan/UBSan and prints a note if they are
# unavailable here.
fuzz:
	$(PYTHON) tools/fuzz.py $(FUZZN)

fuzz-san:
	$(PYTHON) tools/fuzz.py $(FUZZN) --san

# Benchmark: Poet binary vs the handwritten-C baseline in bench/, identical
# clang flags. Passes only on byte-identical stdout and ratio <= 2x.
bench:
	$(PYTHON) tools/bench.py

# Reformat every example in place (idempotent, token-preserving).
fmt:
	$(PYTHON) tools/poetfmt.py examples/*.poet -w

clean:
	$(PYTHON) -c "import glob, os; [os.remove(f) for f in glob.glob('examples/*.exe') + glob.glob('examples/*.c') + glob.glob('*.c') + glob.glob('*.exe') if os.path.isfile(f)]"
