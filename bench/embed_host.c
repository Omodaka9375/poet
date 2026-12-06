/* Embedding demo: a long-lived host re-runs the Poet program many times.

   Phase 1 never resets: the arena grows block by block, which is the
   no-free contract of a single run.

   Phase 2 calls poet_reset() between runs: memory stays flat, proving a
   host can embed a Poet program without leaking across invocations.

   The demo program logs each run, so program stdout is silenced and the
   summary goes to stderr.

   Build:  clang embed_host.c -O2 -DPOET_NO_MAIN -o _embed_host.exe
   (from bench/; the host #includes the generated embed_demo.c)
*/
#include <stdio.h>
#include "embed_demo.c"

#ifdef _WIN32
#define POET_NULL_DEV "NUL"
#else
#define POET_NULL_DEV "/dev/null"
#endif

int main(void) {
    /* phase 1: no reset -> arena and scratch blocks climb */
    fflush(stdout);
    freopen(POET_NULL_DEV, "w", stdout);
    for (int i = 0; i < 3000; ++i) {
        poet_run();
    }
    int grown = poet_arena_blocks();
    int grown_scratch = poet_str_pool_blocks();

    /* phase 2: reset -> flat */
    poet_reset();
    int max_blocks = 0;
    int max_scratch = 0;
    for (int i = 0; i < 3000; ++i) {
        poet_run();
        poet_reset();
        int b = poet_arena_blocks();
        int sb = poet_str_pool_blocks();
        if (b > max_blocks) {
            max_blocks = b;
        }
        if (sb > max_scratch) {
            max_scratch = sb;
        }
    }
    fflush(stdout);

    fprintf(stderr, "no_reset_blocks=%d\n", grown);
    fprintf(stderr, "no_reset_scratch=%d\n", grown_scratch);
    fprintf(stderr, "reset_max_blocks=%d\n", max_blocks);
    fprintf(stderr, "reset_max_scratch=%d\n", max_scratch);
    fprintf(stderr, (max_blocks <= 1 && max_scratch <= 1) ? "EMBED_OK\n" : "EMBED_FAIL\n");
    return (max_blocks <= 1 && max_scratch <= 1) ? 0 : 1;
}
