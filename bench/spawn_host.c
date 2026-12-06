/* Per-task arena demo: a single run that spawns 2000 tasks, each building
   its own 200-element list. Each task's body allocations are reclaimed
   when the task ends, so the global arena stays flat (<= 2 blocks: the
   arg copies and handles). Without per-task arenas this run would grow
   the arena by roughly a dozen blocks.

   Build:  clang spawn_host.c -O2 -DPOET_NO_MAIN -o _spawn_host.exe
   (from bench/; the host #includes the generated spawn_demo.c)
*/
#include <stdio.h>
#include "spawn_demo.c"

#ifdef _WIN32
#define POET_NULL_DEV "NUL"
#else
#define POET_NULL_DEV "/dev/null"
#endif

int main(void) {
    fflush(stdout);
    freopen(POET_NULL_DEV, "w", stdout);
    poet_run();
    int blocks = poet_arena_blocks();
    fflush(stdout);

    fprintf(stderr, "spawn_loop_blocks=%d\n", blocks);
    fprintf(stderr, blocks <= 2 ? "SPAWN_OK\n" : "SPAWN_FAIL\n");
    return blocks <= 2 ? 0 : 1;
}
