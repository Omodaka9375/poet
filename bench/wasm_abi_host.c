/* wasm_abi_host.c: wasm-side consumer of the Poet ABI.
   Provides the extern symbol Poet declared, calls the pub functions. */
#include <stdio.h>
#include <string.h>
#include "abi_demo.h"

double poet_ext_host_scale(double x, double k) { return x * k; }

int main(void) {
    if (square(21) != 441) { puts("FAIL square"); return 1; }
    if (scale(3.5, 2.0) != 7.0) { puts("FAIL scale"); return 1; }
    if (hypot(3.0, 4.0) != 5.0) { puts("FAIL hypot"); return 1; }
    if (strcmp(shout("ok"), "ok") != 0) { puts("FAIL shout"); return 1; }
    if (maxabs(-9, 4) != 9) { puts("FAIL maxabs"); return 1; }
    puts("WASM ABI OK");
    return 0;
}
