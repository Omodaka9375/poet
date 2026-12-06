# What would make Poet stand out

Tested against real competitors (Go run locally on this machine; Rust/Zig from
primary docs - no toolchain here). Acceptance: 63 goldens, 193 coded sites,
94 diag programs, 320 fuzz - all green after every probe below.

## 1. Claim table

| Poet claim | Nearest competitor | Status | Demo |
|---|---|---|---|
| Race-free pmap/preduce/pfilter | Go: goroutines, races caught only by opt-in `-race` runtime flag; OpenMP: no check; Rust: Send/Sync + borrow checker | MOSTLY TRUE, one hole | bench/par_heavy_pmap.poet = 4.71x vs seq, identical output. But attack1b below races. |
| spawn/join isolation (P1204) | Go: goroutines share memory by default (convention, not compiler) | TRUE, no hole found | probe_spawn_global.poet: reading `shared[0]` in a spawned fn is rejected [P1204] |
| Kernel purity (P0900) | Go: nothing; Rust: closures must be Send + 'static | TRUE for bare names, hole for indexed globals | attack2: `log()` in kernel rejected [P0900]; attack1: `shared[0]` in kernel SILENTLY ACCEPTED |
| No GC, portable C | Go: GC + runtime ~2MB; Rust: no GC but real toolchain, not C output | TRUE | par_heavy_pmap.c = 39 KB / 1265 lines (runtime prepended), exe 150 KB, clang only |
| Int is 128-bit | Go int64 wraps silently | TRUE, an underrated differentiator | Poet heavy total = 14729756895666807715194274649113882336; Go same program wraps to -2012467417498259744 |

## 2. Attack results

| Program | Expected (safe design) | Observed |
|---|---|---|
| attack1_shared_list: kernel reads global via `shared[0]` | reject [P0900] | silently accepted, runs, prints 4 |
| attack1b_write_shared: kernel WRITES `shared[0] :: shared[0]+1` inside pmap | reject | **silently accepted, RACES: 8 threads x 125 increments, want 1001, got 563** |
| attack2_impure_kernel: kernel calls `log()` + writes global | reject [P0900] | rejected [P0900] (bare Name and Call caught) |
| attack3_alias_two_tasks: same list into two spawns | reject push on param | rejected [P0512] (list params are fixed-size views) |
| attack4_mutate_param: index-assign on a param list in a ternary | Poet diagnostic | analyzer passes, clang fails with raw C error (internal leak, bad UX, not a race) |
| probe_spawn_global: spawned fn reads `shared[0]` | reject [P1204] | rejected [P1204] |

Root cause of the attack1/1b hole: `_check_purity_function` in poet.py only
flags bare `Name` nodes and `check_external` only inspects `Name` assignment
targets. `Index`/member expressions on a global escape both walkers. The
spawn-isolation walker is stricter, which proves the fix is local: make the
P0900 walker descend into `Index` bases (or reuse the spawn walker).

**UPDATE: FIXED.** The P0900 walker now descends into Index/Member/StructInit/
InterpStr expressions and `check_external` resolves Index/Member assignment
targets via `ext_base`. attack1 -> [P0900] "reads the non-constant variable
'shared'", attack1b -> [P0900] "assigns the external variable 'shared'".
Golden cases added in tests/run_tests.py. Suite: 66 goldens, 193 coded sites,
94 diag, assign/fmt/lsp green, fuzz 330 clean.

## 3. Measurements (this machine, clang 22.1.7, 16 logical CPUs)

- Poet hash-mix kernel, 1M Int: seq ~2000 ms vs pmap+preduce ~390 ms = **5.98x** with POET_POOL_SIZE=16 (was 4.71x at 8 workers; 32 workers is flat on heavy and worse on trivial - 16 is the measured sweet spot), identical output (tools/bench_par.py PASS).
- Go same kernel (int64): seq 2098 ms vs 8 goroutines 302 ms = 6.95x. The remaining gap vs Poet is goroutine scheduling vs the pool's fixed worker count.
- Poet compile+clang: 1.28 s wall for the 1M-element bench. Emitted C 39 KB.
- Go `go run` cold: ~0.5 s toolchain, but ships a GC runtime in every binary; Poet's exe is 150 KB with no runtime dependency beyond the C library.

## 4. Verdict

The niche Poet can own today: **"the language where parallel loops are
race-free by construction, compile to readable C, and carry no runtime."**
Nothing else combines all three: Go has none of the three, Rust has no C
output and a heavy toolchain, OpenMP/C has zero safety, Zig has no
race-freedom story. The 128-bit Int is a free bonus differentiator nobody
advertises.

What blocks the claim: attack1b. Today the headline sentence is falsifiable
in 16 lines of Poet, and the green test suite does not know it - no golden,
no diag case covers a kernel indexing a global. A falsifiable headline is
worse than no headline.

Smallest change to close the gap: in `_check_purity_function`, walk
`Index` (and member) expression bases for `top_vars`, and let
`check_external` see `Index` assignment targets; add diag cases P0900
"kernel indexes a global" and a golden that shows the rejection. That turns
the headline from a claim into a property, and it is the difference between
"Poet, a toy" and "Poet, the race-free-by-construction C compiler".
