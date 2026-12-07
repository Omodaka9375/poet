#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <math.h>

/* the scratch pool is thread-local: spawned tasks get their own pool, so
   string temporaries are built without any locking. The pool grows in
   malloc'd blocks (no fixed cap), so strings of any size work; it is
   reclaimed by poet_str_reset(), which runs at poet_reset(), at task
   end, and after every pool task. */
#ifdef _WIN32
#define POET_TLS __declspec(thread)
#else
#define POET_TLS __thread
#endif

typedef struct poet_str_block_s { struct poet_str_block_s* next; size_t cap, used; } poet_str_block;
static POET_TLS poet_str_block* poet_str_head = NULL;
static POET_TLS size_t poet_str_next_cap = 1u << 16;

static char* poet_pool_alloc(size_t n) {
    n += 1;
    if (poet_str_head == NULL || poet_str_head->used + n > poet_str_head->cap) {
        size_t hdr = (sizeof(poet_str_block) + 15u) & ~(size_t)15u;
        size_t cap = poet_str_next_cap;
        if (cap < (1u << 20)) {
            poet_str_next_cap = cap * 2;
        }
        if (n + hdr > cap) {
            cap = n + hdr;
        }
        poet_str_block* b = (poet_str_block*)malloc(hdr + cap);
        if (b == NULL) {
            fprintf(stderr, "runtime error: out of memory\n");
            exit(1);
        }
        b->next = poet_str_head;
        b->cap = cap;
        b->used = 0;
        poet_str_head = b;
    }
    char* dst = (char*)poet_str_head + ((sizeof(poet_str_block) + 15u) & ~(size_t)15u)
                + poet_str_head->used;
    poet_str_head->used += n;
    return dst;
}

/* reclaim this thread's string scratch; only safe when no surviving
   string points into it (poet_reset, task end, after a pool task) */
static void poet_str_reset(void) {
    poet_str_block* b = poet_str_head;
    while (b != NULL) {
        poet_str_block* next = b->next;
        free(b);
        b = next;
    }
    poet_str_head = NULL;
    poet_str_next_cap = 1u << 16;
}

static int poet_str_pool_blocks(void) {
    int n = 0;
    for (poet_str_block* b = poet_str_head; b != NULL; b = b->next) {
        ++n;
    }
    return n;
}

static char* poet_pool_write(const char* a, const char* b) {
    size_t la = strlen(a), lb = strlen(b);
    char* dst = poet_pool_alloc(la + lb);
    memcpy(dst, a, la);
    memcpy(dst + la, b, lb);
    dst[la + lb] = 0;
    return dst;
}

/* Result: value-or-error (no exceptions; checked by unwrap) */
typedef struct { int ok; __int128 value; const char* err; } poet_res;

static poet_res poet_ok(__int128 v) {
    poet_res r; r.ok = 1; r.value = v; r.err = ""; return r;
}
static poet_res poet_fail(const char* msg) {
    poet_res r; r.ok = 0; r.value = 0; r.err = msg; return r;
}
static int poet_res_is_ok(poet_res r) { return r.ok; }
static const char* poet_res_err(poet_res r) { return r.err; }
static __int128 poet_res_unwrap(poet_res r) {
    if (!r.ok) {
        fprintf(stderr, "runtime error: unwrap of a failed result: %s\n", r.err);
        exit(1);
    }
    return r.value;
}

/* dynamic list header: len, capacity, data pointer */
typedef struct { long long len; long long cap; __int128* data; } poet_li;
typedef struct { long long len; long long cap; double* data; } poet_lf;
typedef struct { long long len; long long cap; const char** data; } poet_ls;

/* ---- arena: every Poet heap allocation lives in bump blocks ----
   Nothing is freed during a run (the no-free contract is unchanged).
   Spawned tasks get a per-task arena (poet_task_arena) that is reclaimed
   when the task ends, so loops that spawn tasks do not grow memory.
   poet_reset() reclaims the global arena at once; a long-lived host calls
   it between poet_run() invocations for flat memory. */
typedef struct poet_block_s { struct poet_block_s* next; size_t cap, used; } poet_block;
typedef struct poet_arena_s { poet_block* head; } poet_arena_s;
static poet_arena_s poet_global_arena = { 0 };
static POET_TLS poet_arena_s* poet_task_arena = NULL;

static void* poet_arena_alloc(poet_arena_s* a, size_t n) {
    n = (n + 15u) & ~(size_t)15u;
    if (a->head == NULL || a->head->used + n > a->head->cap) {
        size_t hdr = (sizeof(poet_block) + 15u) & ~(size_t)15u;
        size_t cap = 1u << 20;   /* 1 MB blocks */
        if (n + hdr > cap) {
            cap = n + hdr;
        }
        poet_block* b = (poet_block*)malloc(hdr + cap);
        if (b == NULL) {
            fprintf(stderr, "runtime error: out of memory\n");
            exit(1);
        }
        b->next = a->head;
        b->cap = cap;
        b->used = 0;
        a->head = b;
    }
    void* p = (void*)((char*)a->head + ((sizeof(poet_block) + 15u) & ~(size_t)15u)
                      + a->head->used);
    a->head->used += n;
    return p;
}

static void poet_arena_free(poet_arena_s* a) {
    poet_block* b = a->head;
    while (b != NULL) {
        poet_block* next = b->next;
        free(b);
        b = next;
    }
    a->head = NULL;
}

static void* poet_amalloc(size_t n) {
    return poet_arena_alloc(poet_task_arena ? poet_task_arena : &poet_global_arena, n);
}

/* the global arena is written from many threads at once (parallel string
   kernels copy their results into it), so its bump allocation must be
   serialized. Task arenas are thread-local and stay lock-free;
   POET_NO_THREADS builds are single-threaded and skip the lock. */
#ifndef POET_NO_THREADS
#if defined(_WIN32)
#include <windows.h>
static SRWLOCK poet_glock = SRWLOCK_INIT;
#else
#include <pthread.h>
static pthread_mutex_t poet_glock = PTHREAD_MUTEX_INITIALIZER;
#endif
#endif

/* caller-lifetime allocation: always the global arena, even when called
   from inside a task (whose arena dies with the task) */
static void* poet_galloc(size_t n) {
#ifndef POET_NO_THREADS
#if defined(_WIN32)
    AcquireSRWLockExclusive(&poet_glock);
    void* p = poet_arena_alloc(&poet_global_arena, n);
    ReleaseSRWLockExclusive(&poet_glock);
#else
    pthread_mutex_lock(&poet_glock);
    void* p = poet_arena_alloc(&poet_global_arena, n);
    pthread_mutex_unlock(&poet_glock);
#endif
    return p;
#else
    return poet_arena_alloc(&poet_global_arena, n);
#endif
}

/* copy a string into caller-lifetime memory (kernel results, task rets) */
static const char* poet_gcopy_str(const char* s) {
    size_t n = strlen(s);
    char* d = (char*)poet_galloc(n + 1);
    memcpy(d, s, n + 1);
    return d;
}

/* arena realloc: copy to a fresh bump; the old bytes are reclaimed at
   the next reset (or task end), which is the arena contract */
static void* poet_agrow(void* p, size_t old_n, size_t new_n) {
    void* q = poet_amalloc(new_n);
    if (p != NULL) {
        memcpy(q, p, old_n < new_n ? old_n : new_n);
    }
    return q;
}

/* live global-arena blocks (task arenas are transient and not counted) */
static int poet_arena_blocks(void) {
    int n = 0;
    for (poet_block* b = poet_global_arena.head; b != NULL; b = b->next) {
        ++n;
    }
    return n;
}

/* reclaim the global arena; call between poet_run() invocations */
static void poet_reset(void) {
    poet_arena_free(&poet_global_arena);
    poet_str_reset();
}

static void* poet_xmalloc(size_t n) {
    return poet_amalloc(n);
}

static char* poet_str_concat(const char* a, const char* b) {
    return poet_pool_write(a, b);
}

/* portable 128-bit <-> double conversions (no libgcc dependency) */
static inline double poet_i2f(__int128 v) {
    unsigned __int128 u = v < 0 ? (unsigned __int128)(-v) : (unsigned __int128)v;
    double d = (double)(unsigned long long)(u >> 64) * 18446744073709551616.0 +
               (double)(unsigned long long)u;
    return v < 0 ? -d : d;
}

static inline __int128 poet_f2i(double d) {
    if (!(d == d)) {
        return (__int128)0;
    }
    if (d < 0) {
        return -poet_f2i(-d);
    }
    if (d >= 18446744073709551616.0 * 18446744073709551616.0) {
        return (__int128)0 - 1;
    }
    unsigned long long h = (unsigned long long)(d / 18446744073709551616.0);
    unsigned long long l =
        (unsigned long long)(d - (double)h * 18446744073709551616.0);
    return ((__int128)h << 64) | (__int128)l;
}

/* libgcc-compat shims: clang emits __floattidf/__fixdfti calls for
 * implicit 128-bit <-> double conversions; MSVC/UCRT ships neither.
 * On gcc/linux the libgcc member is only pulled when still undefined,
 * so a local definition never conflicts. */
double __floattidf(__int128 v) {
    return poet_i2f(v);
}

__int128 __fixdfti(double d) {
    return poet_f2i(d);
}

double __floatuntidf(unsigned __int128 v) {
    return (double)(unsigned long long)(v >> 64) * 18446744073709551616.0 +
           (double)(unsigned long long)v;
}

unsigned __int128 __fixunsdfti(double d) {
    if (!(d == d) || d <= 0.0) {
        return (unsigned __int128)0;
    }
    if (d >= 18446744073709551616.0 * 18446744073709551616.0) {
        return (unsigned __int128)0 - 1;
    }
    unsigned long long h = (unsigned long long)(d / 18446744073709551616.0);
    unsigned long long l =
        (unsigned long long)(d - (double)h * 18446744073709551616.0);
    return ((unsigned __int128)h << 64) | (unsigned __int128)l;
}


static int poet_u128_shr1(unsigned __int128* v) {
    int lo = (int)(*v & 1);
    *v >>= 1;
    return lo;
}

static __int128 poet_div_ll(__int128 a, __int128 b) {
    if (b == 0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    if (a >= -9223372036854775807LL - 1 && a <= 9223372036854775807LL &&
        b >= -9223372036854775807LL - 1 && b <= 9223372036854775807LL) {
        return (long long)a / (long long)b;
    }
    /* restoring division on unsigned 128-bit */
    unsigned __int128 ua = a < 0 ? (unsigned __int128)(-(a + 1)) + 1 : (unsigned __int128)a;
    unsigned __int128 ub = b < 0 ? (unsigned __int128)(-(b + 1)) + 1 : (unsigned __int128)b;
    int neg = (a < 0) != (b < 0);
    unsigned __int128 q = 0, r = 0;
    for (int i = 127; i >= 0; i--) {
        r <<= 1;
        r |= (ua >> i) & 1;
        if (r >= ub) {
            r -= ub;
            q |= (unsigned __int128)1 << i;
        }
    }
    if (neg) {
        q = (unsigned __int128)(q - 1) ; /* two's complement negate */
        q = ~q + 1;
    }
    return (__int128)q;
}

static __int128 poet_mod_ll(__int128 a, __int128 b) {
    if (b == 0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    if (a >= -9223372036854775807LL - 1 && a <= 9223372036854775807LL &&
        b >= -9223372036854775807LL - 1 && b <= 9223372036854775807LL) {
        return (long long)a % (long long)b;
    }
    unsigned __int128 ua = a < 0 ? (unsigned __int128)(-(a + 1)) + 1 : (unsigned __int128)a;
    unsigned __int128 ub = b < 0 ? (unsigned __int128)(-(b + 1)) + 1 : (unsigned __int128)b;
    unsigned __int128 q = 0, r = 0;
    for (int i = 127; i >= 0; i--) {
        r <<= 1;
        r |= (ua >> i) & 1;
        if (r >= ub) {
            r -= ub;
            q |= (unsigned __int128)1 << i;
        }
    }
    if (a < 0 && r != 0) {
        r = ub - r;
    }
    return (__int128)r;
}

static double poet_div_f(double a, double b) {
    if (b == 0.0) {
        fprintf(stderr, "runtime error: division by zero\n");
        exit(1);
    }
    return a / b;
}

/* ---- math builtins (pure; usable inside parallel kernels) ---- */
static __int128 poet_abs_i(__int128 a) { return a < 0 ? -a : a; }
static double poet_abs_f(double a) { return fabs(a); }
static double poet_sqrt_f(double a) { return sqrt(a); }
static double poet_exp_f(double a) { return exp(a); }
static double poet_ln_f(double a) { return log(a); }
static double poet_pow_f(double a, double b) { return pow(a, b); }
static double poet_floor_f(double a) { return floor(a); }
static double poet_ceil_f(double a) { return ceil(a); }
static double poet_round_f(double a) { return round(a); }
static __int128 poet_min_i(__int128 a, __int128 b) { return a < b ? a : b; }
static __int128 poet_max_i(__int128 a, __int128 b) { return a > b ? a : b; }
static double poet_min_f(double a, double b) { return a < b ? a : b; }
static double poet_max_f(double a, double b) { return a > b ? a : b; }

static __int128 poet_at(const __int128* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static __int128* poet_at_ref(const __int128* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (__int128*)&a[i];
}

static double poet_at_f(const double* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static double* poet_at_ref_f(const double* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (double*)&a[i];
}

static const char* poet_at_s(const char* const* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
}

static const char** poet_at_ref_s(const char* const* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return (const char**)&a[i];
}

/* bounds-checked index for struct-element lists, whose storage is a plain
   C array of the struct type (no per-type poet_at variant exists) */
static long long poet_checked_idx(long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return i;
}

/* --- dynamic lists --- */
static void poet_dyn_oob(long long i, long long n) {
    fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
    exit(1);
}

static void poet_ensure_cap_i(poet_li* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(__int128), (size_t)cap * sizeof(__int128));
    l->cap = cap;
}
static void poet_push_i(poet_li* l, __int128 v) {
    poet_ensure_cap_i(l, l->len + 1);
    l->data[l->len++] = v;
}
static __int128 poet_pop_i(poet_li* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_i(poet_li* l, long long i, __int128 v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_i(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(__int128));
    l->data[i] = v;
    l->len++;
}
static __int128 poet_remove_i(poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    __int128 v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(__int128));
    l->len--;
    return v;
}
static __int128 poet_dyn_set_i(poet_li* l, long long i, __int128 v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static __int128* poet_dyn_at_i(poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static __int128 poet_dyn_get_i(const poet_li* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_li poet_copy_i(const poet_li* src) {
    poet_li d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(__int128));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(__int128));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_li poet_gcopy_i(const poet_li* src) {
    poet_li d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(__int128));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(__int128));
    return d;
}

static void poet_ensure_cap_f(poet_lf* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(double), (size_t)cap * sizeof(double));
    l->cap = cap;
}
static void poet_push_f(poet_lf* l, double v) {
    poet_ensure_cap_f(l, l->len + 1);
    l->data[l->len++] = v;
}
static double poet_pop_f(poet_lf* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_f(poet_lf* l, long long i, double v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_f(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(double));
    l->data[i] = v;
    l->len++;
}
static double poet_remove_f(poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    double v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(double));
    l->len--;
    return v;
}
static double poet_dyn_set_f(poet_lf* l, long long i, double v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static double* poet_dyn_at_f(poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static double poet_dyn_get_f(const poet_lf* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_lf poet_copy_f(const poet_lf* src) {
    poet_lf d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(double));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(double));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_lf poet_gcopy_f(const poet_lf* src) {
    poet_lf d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(double));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(double));
    return d;
}

static void poet_ensure_cap_s(poet_ls* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(char*), (size_t)cap * sizeof(char*));
    l->cap = cap;
}
static void poet_push_s(poet_ls* l, const char* v) {
    poet_ensure_cap_s(l, l->len + 1);
    l->data[l->len++] = v;
}
static const char* poet_pop_s(poet_ls* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_s(poet_ls* l, long long i, const char* v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_s(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(char*));
    l->data[i] = v;
    l->len++;
}
static const char* poet_remove_s(poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    const char* v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(char*));
    l->len--;
    return v;
}
static const char* poet_dyn_set_s(poet_ls* l, long long i, const char* v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static const char** poet_dyn_at_s(poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static const char* poet_dyn_get_s(const poet_ls* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_ls poet_copy_s(const poet_ls* src) {
    poet_ls d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(char*));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(char*));
    return d;
}

/* caller-lifetime copy for spawn arguments: always the global arena,
   safe when the spawner is itself a task */
static poet_ls poet_gcopy_s(const poet_ls* src) {
    poet_ls d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_galloc((size_t)d.cap * sizeof(char*));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(char*));
    return d;
}

static int poet_str_cmp(const char* a, const char* b) { return strcmp(a, b); }

static long long poet_str_len(const char* s) { return (long long)strlen(s); }

static long long poet_str_find(const char* hay, const char* needle) {
    const char* p = strstr(hay, needle);
    return p ? (long long)(p - hay) : -1LL;
}

static const char* poet_str_slice(const char* s, long long start, long long end) {
    long long n = (long long)strlen(s);
    if (start < 0) start = 0;
    if (end > n) end = n;
    if (start > end) { start = end; }
    char* dst = poet_pool_alloc((size_t)(end - start));
    memcpy(dst, s + start, (size_t)(end - start));
    dst[end - start] = 0;
    return dst;
}

static void poet_log_int(long long v) { printf("%lld\n", v); }

static char* poet_str_from_i128(__int128 v) {
    char tmp[48];
    int pos = 0;
    unsigned __int128 u;
    size_t need = 1;
    if (v < 0) {
        need += 1;
        u = (unsigned __int128)(-(v + 1)) + 1;
    } else {
        u = (unsigned __int128)v;
    }
    if (u == 0) {
        tmp[pos++] = '0';
    }
    while (u > 0) {
        tmp[pos++] = (char)('0' + (int)(u % 10));
        u /= 10;
    }
    need += (size_t)pos;
    size_t w = 0;
    char* dst = poet_pool_alloc(need);
    if (v < 0) {
        dst[w++] = '-';
    }
    while (pos > 0) {
        dst[w++] = tmp[--pos];
    }
    dst[w] = 0;
    return dst;
}

static char* poet_str_from_float(double v) {
    char buf[40];
    snprintf(buf, 40, "%g", v);
    size_t n = strlen(buf);
    char* dst = poet_pool_alloc(n);
    memcpy(dst, buf, n + 1);
    return dst;
}

static char* poet_str_from_bool(int v) {
    char* dst = poet_pool_alloc(5);
    if (v) {
        memcpy(dst, "true", 5);
    } else {
        memcpy(dst, "false", 6);
    }
    return dst;
}

static void poet_log_i128(__int128 v) {
    char buf[48];
    int pos = 0;
    unsigned __int128 u;
    if (v < 0) {
        putchar('-');
        u = (unsigned __int128)(-(v + 1)) + 1;
    } else {
        u = (unsigned __int128)v;
    }
    if (u == 0) {
        putchar('0');
    }
    while (u > 0) {
        buf[pos++] = (char)('0' + (int)(u % 10));
        u /= 10;
    }
    while (pos > 0) {
        putchar(buf[--pos]);
    }
    putchar('\n');
}
static void poet_log_float(double v) { printf("%g\n", v); }
static void poet_log_bool(int v) { printf("%s\n", v ? "true" : "false"); }
static void poet_log_str(const char* v) { printf("%s\n", v); }

/* Kernel slicing applies to both builds: POET_NO_THREADS drains the same
   batch on the calling thread instead of the worker pool. */
#define POET_POOL_SIZE 16
#define POET_BATCH_SLICES (POET_POOL_SIZE * 4)

/* ---- concurrency: spawn/join (isolated tasks) and pmap/preduce (pure
   parallel kernels). Tasks receive deep copies and cannot read globals,
   so they cannot race; the scratch pool is thread-local. ---- */
#ifndef POET_NO_THREADS
#if defined(_WIN32)
#include <windows.h>
typedef HANDLE poet_thread_t;
#else
#include <pthread.h>
typedef pthread_t poet_thread_t;
#endif

typedef struct {
    poet_thread_t t;
    int joined;
    int has_ret;
    int is_list;
    __int128 ri;
    double rf;
    const char* rs;
    void* rl;
} poet_h;

typedef struct { void (*fn)(void*); void* arg; } poet_task;

#if defined(_WIN32)
static DWORD WINAPI poet_task_tramp(LPVOID p) {
#else
static void* poet_task_tramp(void* p) {
#endif
    poet_task t = *(poet_task*)p;
    poet_arena_s local = { 0 };
    poet_task_arena = &local;   /* task body allocations die with the task */
    t.fn(t.arg);
    poet_task_arena = NULL;
    poet_arena_free(&local);
    poet_str_reset();   /* the task's scratch dies with the task */
#if defined(_WIN32)
    return 0;
#else
    return NULL;
#endif
}

static poet_h* poet_spawn_run(poet_h* h, void (*fn)(void*), void* arg) {
    memset(h, 0, sizeof(*h));
    poet_task* tp = (poet_task*)poet_xmalloc(sizeof(poet_task));
    tp->fn = fn;
    tp->arg = arg;
#if defined(_WIN32)
    h->t = CreateThread(NULL, 0, poet_task_tramp, tp, 0, NULL);
    if (h->t == NULL) {
        fprintf(stderr, "runtime error: spawn failed\n");
        exit(1);
    }
#else
    if (pthread_create(&h->t, NULL, poet_task_tramp, tp) != 0) {
        fprintf(stderr, "runtime error: spawn failed\n");
        exit(1);
    }
#endif
    return h;
}

static void poet_join_common(poet_h* h) {
    if (h->joined) {
        return;
    }
#if defined(_WIN32)
    WaitForSingleObject(h->t, INFINITE);
    CloseHandle(h->t);
#else
    pthread_join(h->t, NULL);
#endif
    h->joined = 1;
}

static void poet_join_v(poet_h* h) { poet_join_common(h); }
static __int128 poet_join_i(poet_h* h) { poet_join_common(h); return h->ri; }
static double poet_join_f(poet_h* h) { poet_join_common(h); return h->rf; }
static int poet_join_b(poet_h* h) { poet_join_common(h); return (int)h->ri; }
/* a string result was built in the task's thread-local pool, which dies
   with the task's thread: copy it into this thread's pool */
static const char* poet_join_s(poet_h* h) {
    poet_join_common(h);
    size_t n = strlen(h->rs);
    char* dst = poet_pool_alloc(n);
    memcpy(dst, h->rs, n + 1);
    return dst;
}
static void* poet_join_l(poet_h* h) { poet_join_common(h); return h->rl; }

static void poet_store_ret_i(poet_h* h, __int128 v) { h->ri = v; h->has_ret = 1; }
static void poet_store_ret_f(poet_h* h, double v) { h->rf = v; h->has_ret = 1; }
static void poet_store_ret_b(poet_h* h, int v) { h->ri = (__int128)v; h->has_ret = 1; }
static void poet_store_ret_s(poet_h* h, const char* v) {
    /* the task thread's TLS scratch dies with the thread: copy to
       caller-lifetime memory */
    size_t n = strlen(v);
    char* dst = (char*)poet_galloc(n + 1);
    memcpy(dst, v, n + 1);
    h->rs = dst;
    h->has_ret = 1;
}
static void poet_store_ret_l(poet_h* h, void* header, size_t size, size_t elem_size) {
    /* the task's arena dies with the task: copy header AND data into
       caller-lifetime (global) memory */
    poet_li* src = (poet_li*)header;
    poet_li* dst = (poet_li*)poet_galloc(size);
    memcpy(dst, src, size);
    dst->data = poet_galloc((size_t)src->len * elem_size);
    memcpy(dst->data, src->data, (size_t)src->len * elem_size);
    h->rl = dst;
    h->is_list = 1;
}

static void poet_store_ret_ls(poet_h* h, poet_ls* src) {
    /* string elements live in the task's scratch: copy each one into
       caller-lifetime memory */
    poet_ls* dst = (poet_ls*)poet_galloc(sizeof(poet_ls));
    dst->len = src->len;
    dst->cap = src->len > 0 ? src->len : 4;
    dst->data = (const char**)poet_galloc((size_t)dst->cap * sizeof(const char*));
    for (long long i = 0; i < src->len; ++i) {
        dst->data[i] = poet_gcopy_str(src->data[i]);
    }
    h->rl = dst;
    h->is_list = 1;
}

static void* poet_galloc_and_copy(const void* src, size_t size) {
    void* dst = poet_galloc(size);
    memcpy(dst, src, size);
    return dst;
}

static void* poet_spawn_copy_args(void* src, size_t size) {
    return poet_galloc_and_copy(src, size);
}

/* ---- persistent worker pool for short parallel kernels ----
   POET_POOL_SIZE workers are started lazily on the first kernel call and
   reused for every later call, so pmap/pfilter/preduce never pay thread
   creation again. Each worker owns a two-event mailbox: the caller posts
   one task and waits for that worker's done event. No shared queue: the
   kernels split into G disjoint slices, one per worker. */

#define POET_BATCH_TASK ((poet_pool_task*)1)   /* sentinel: "pull from the batch" */

/* shared batch state for the current oversubscribed run */
static void (*poet_batch_fn)(void*) = 0;
static void** poet_batch_args = 0;
static long poet_batch_n = 0;
#if defined(_WIN32)
static volatile long poet_batch_next = 0;
#else
static long poet_batch_next = 0;
#endif

#if defined(_WIN32)
static long poet_batch_claim(void) {
    return InterlockedIncrement((volatile LONG*)&poet_batch_next) - 1;
}
#else
static long poet_batch_claim(void) {
    return __atomic_fetch_add(&poet_batch_next, 1, __ATOMIC_RELAXED);
}
#endif

typedef struct {
    void (*fn)(void*);
    void* arg;
    volatile long done;
} poet_pool_task;

typedef struct {
#if defined(_WIN32)
    HANDLE wake;          /* auto-reset: "run your task" */
    HANDLE done_ev;       /* auto-reset: "task finished" */
#else
    pthread_mutex_t mu;
    pthread_cond_t cv;
    int has_task;
    int done;
#endif
    poet_pool_task* task;
    poet_thread_t thread;
} poet_pool_worker;

static poet_pool_worker poet_pool[POET_POOL_SIZE];
static int poet_pool_up = 0;

#if defined(_WIN32)
static DWORD WINAPI poet_pool_worker_run(LPVOID p) {
#else
static void* poet_pool_worker_run(void* p) {
#endif
    poet_pool_worker* w = (poet_pool_worker*)p;
    for (;;) {
#if defined(_WIN32)
        WaitForSingleObject(w->wake, INFINITE);
#else
        pthread_mutex_lock(&w->mu);
        while (!w->has_task) {
            pthread_cond_wait(&w->cv, &w->mu);
        }
        pthread_mutex_unlock(&w->mu);
#endif
        poet_pool_task* t = w->task;
        w->task = NULL;
        if (t == POET_BATCH_TASK) {
            /* oversubscribed batch: claim and run slices until empty */
            for (;;) {
                long idx = poet_batch_claim();
                if (idx >= poet_batch_n) {
                    break;
                }
                poet_batch_fn(poet_batch_args[idx]);
            }
            poet_str_reset();   /* worker scratch held only temporaries */
#if defined(_WIN32)
            SetEvent(w->done_ev);
#else
            pthread_mutex_lock(&w->mu);
            w->done = 1;
            w->has_task = 0;
            pthread_cond_broadcast(&w->cv);
            pthread_mutex_unlock(&w->mu);
#endif
            continue;
        }
        if (t == NULL) {
            break;   /* NULL task: shut the worker down */
        }
        t->fn(t->arg);
        poet_str_reset();   /* worker scratch held only temporaries */
        t->done = 1;
#if defined(_WIN32)
        SetEvent(w->done_ev);
#else
        pthread_mutex_lock(&w->mu);
        w->done = 1;
        w->has_task = 0;
        pthread_cond_broadcast(&w->cv);
        pthread_mutex_unlock(&w->mu);
#endif
    }
    return 0;
}

static void poet_pool_init(void) {
    if (poet_pool_up) {
        return;
    }
    poet_pool_up = 1;
    for (int i = 0; i < POET_POOL_SIZE; ++i) {
        poet_pool_worker* w = &poet_pool[i];
        w->task = NULL;
#if defined(_WIN32)
        w->wake = CreateEvent(NULL, FALSE, FALSE, NULL);
        w->done_ev = CreateEvent(NULL, FALSE, FALSE, NULL);
        if (w->wake == NULL || w->done_ev == NULL) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#else
        pthread_mutex_init(&w->mu, NULL);
        pthread_cond_init(&w->cv, NULL);
        w->has_task = 0;
        w->done = 0;
#endif
#if defined(_WIN32)
        w->thread = CreateThread(NULL, 0, poet_pool_worker_run, w, 0, NULL);
        if (w->thread == NULL) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#else
        if (pthread_create(&w->thread, NULL, poet_pool_worker_run, w) != 0) {
            fprintf(stderr, "runtime error: pool init failed\n");
            exit(1);
        }
#endif
    }
}

/* post one task to worker k and block until it is done */
static void poet_pool_submit(int k, poet_pool_task* t) {
    poet_pool_worker* w = &poet_pool[k];
    w->task = t;
#if defined(_WIN32)
    SetEvent(w->wake);
    WaitForSingleObject(w->done_ev, INFINITE);
#else
    pthread_mutex_lock(&w->mu);
    w->done = 0;
    w->has_task = 1;
    pthread_cond_signal(&w->cv);
    pthread_mutex_unlock(&w->mu);
    pthread_mutex_lock(&w->mu);
    while (!w->done) {
        pthread_cond_wait(&w->cv, &w->mu);
    }
    w->has_task = 0;
    pthread_mutex_unlock(&w->mu);
#endif
}

/* post n tasks and wait for all of them. n may exceed the worker count:
   extra slices sit in a shared batch and every worker pulls the next
   unclaimed slice when it finishes. */
static void poet_pool_run_all(int n, void (*fn)(void*), void** args) {
    poet_pool_init();
    poet_pool_task tasks[POET_POOL_SIZE];
    if (n > POET_POOL_SIZE) {
        poet_batch_fn = fn;
        poet_batch_args = args;
        poet_batch_n = n;
        poet_batch_next = 0;
        for (int k = 0; k < POET_POOL_SIZE; ++k) {
            poet_pool_worker* w = &poet_pool[k];
            w->task = POET_BATCH_TASK;
#if defined(_WIN32)
            SetEvent(w->wake);
#else
            pthread_mutex_lock(&w->mu);
            w->done = 0;
            w->has_task = 1;
            pthread_cond_signal(&w->cv);
            pthread_mutex_unlock(&w->mu);
#endif
        }
        for (int k = 0; k < POET_POOL_SIZE; ++k) {
            poet_pool_worker* w = &poet_pool[k];
#if defined(_WIN32)
            WaitForSingleObject(w->done_ev, INFINITE);
#else
            pthread_mutex_lock(&w->mu);
            while (!w->done) {
                pthread_cond_wait(&w->cv, &w->mu);
            }
            w->has_task = 0;
            pthread_mutex_unlock(&w->mu);
#endif
        }
        return;
    }
    for (int k = 0; k < n; ++k) {
        tasks[k].fn = fn;
        tasks[k].arg = args[k];
        tasks[k].done = 0;
    }
    for (int k = 0; k < n; ++k) {
        poet_pool_worker* w = &poet_pool[k];
        w->task = &tasks[k];
#if defined(_WIN32)
        SetEvent(w->wake);
#else
        pthread_mutex_lock(&w->mu);
        w->done = 0;
        w->has_task = 1;
        pthread_cond_signal(&w->cv);
        pthread_mutex_unlock(&w->mu);
#endif
    }
    for (int k = 0; k < n; ++k) {
        poet_pool_worker* w = &poet_pool[k];
#if defined(_WIN32)
        WaitForSingleObject(w->done_ev, INFINITE);
#else
        pthread_mutex_lock(&w->mu);
        while (!w->done) {
            pthread_cond_wait(&w->cv, &w->mu);
        }
        w->has_task = 0;
        pthread_mutex_unlock(&w->mu);
#endif
    }
}

#else
/* POET_NO_THREADS: single-threaded fallback (WebAssembly and friends).
   spawn runs its task synchronously; kernels run every slice on the
   calling thread. Every helper keeps the threaded ABI, so generated
   code is identical for both builds. */
typedef struct {
    int joined;
    int has_ret;
    int is_list;
    __int128 ri;
    double rf;
    const char* rs;
    void* rl;
} poet_h;

static poet_h* poet_spawn_run(poet_h* h, void (*fn)(void*), void* arg) {
    memset(h, 0, sizeof(*h));
    fn(arg);   /* synchronous: the task runs to completion here */
    return h;
}

static void poet_join_common(poet_h* h) { (void)h; }
static void poet_join_v(poet_h* h) { poet_join_common(h); }
static __int128 poet_join_i(poet_h* h) { poet_join_common(h); return h->ri; }
static double poet_join_f(poet_h* h) { poet_join_common(h); return h->rf; }
static int poet_join_b(poet_h* h) { poet_join_common(h); return (int)h->ri; }
static const char* poet_join_s(poet_h* h) { poet_join_common(h); return h->rs; }
static void* poet_join_l(poet_h* h) { poet_join_common(h); return h->rl; }

static void poet_store_ret_i(poet_h* h, __int128 v) { h->ri = v; h->has_ret = 1; }
static void poet_store_ret_f(poet_h* h, double v) { h->rf = v; h->has_ret = 1; }
static void poet_store_ret_b(poet_h* h, int v) { h->ri = (__int128)v; h->has_ret = 1; }
static void poet_store_ret_s(poet_h* h, const char* v) { h->rs = v; h->has_ret = 1; }
static void poet_store_ret_l(poet_h* h, void* header, size_t size, size_t elem_size) {
    /* the task ran on this thread: allocations already live in the
       global arena, only the stack-local header must be copied out */
    (void)elem_size;
    poet_li* dst = (poet_li*)poet_galloc(size);
    memcpy(dst, header, size);
    h->rl = dst;
    h->is_list = 1;
}
static void poet_store_ret_ls(poet_h* h, poet_ls* src) {
    poet_ls* dst = (poet_ls*)poet_galloc(sizeof(poet_ls));
    dst->len = src->len;
    dst->cap = src->len > 0 ? src->len : 4;
    dst->data = (const char**)poet_galloc((size_t)dst->cap * sizeof(const char*));
    for (long long i = 0; i < src->len; ++i) {
        dst->data[i] = src->data[i];   /* this thread's pool: strings stay valid */
    }
    h->rl = dst;
    h->is_list = 1;
}

static void* poet_spawn_copy_args(void* src, size_t size) {
    (void)size;
    return src;   /* no thread escape: the args live as long as the task */
}

static void poet_pool_run_all(int n, void (*fn)(void*), void** args) {
    for (int k = 0; k < n; ++k) {
        fn(args[k]);
        poet_str_reset();
    }
}
#endif   /* POET_NO_THREADS */

/* ---- pmap/preduce cell: one element job's input and result ---- */
typedef struct {
    void* list;          /* source list header (poet_l*) */
    long long index;     /* element index */
    void* out_list;      /* destination list header (result elem kind) */
    __int128 ri;
    double rf;
    const char* rs;
} poet_pm_cell;

/* pmap with an Int-returning pure function over an Int list */
typedef struct {
    const __int128* data;
    long long len;
    __int128* out;
    __int128 (*f)(__int128);
} poet_pmap_ii_args;

typedef struct {
    const __int128* data;
    __int128* out;
    long long start;
    long long len;
    __int128 (*f)(__int128);
} poet_pmap_ii_slice;

static void poet_pmap_ii_slice_run(void* p) {
    poet_pmap_ii_slice* s = (poet_pmap_ii_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}

static poet_li poet_pmap_ii(void (*unused)(void*), poet_li* src,
                            __int128 (*f)(__int128)) {
    (void)unused;
    poet_li out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = poet_xmalloc((size_t)out.cap * sizeof(__int128));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                           : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_ii_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = src->data;
        slices[k].out = out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_ii_slice_run, args);
    } else {
        poet_pmap_ii_slice_run(&slices[0]);
    }
    return out;
}

/* pfilter: keep elements where a pure Bool predicate holds.
   One worker thread per call; the result list is built by the worker and
   the header copied back. Generic over the element type via the macros
   below (element C type + dyn helpers come from the caller's suffix). */

typedef struct {
    void* data;
    void* out;
    long long len;
    long long* out_len;
    int (*tramp)(void*, long long);
    void* f;
    size_t elem_size;
} poet_pfilter_args;

static void poet_pfilter_run(void* p) {
    poet_pfilter_args* a = (poet_pfilter_args*)p;
    char* dst = (char*)a->out;
    const char* src = (const char*)a->data;
    long long kept = 0;
    for (long long i = 0; i < a->len; ++i) {
        if (a->tramp(a->f, (long long)(src + (size_t)i * a->elem_size))) {
            memcpy(dst + (size_t)kept * a->elem_size,
                   src + (size_t)i * a->elem_size, a->elem_size);
            ++kept;
        }
    }
    *a->out_len = kept;
}

typedef struct {
    void* data;
    void* out;
    long long start;
    long long len;
    long long kept;
    int (*tramp)(void*, long long);
    void* f;
    size_t elem_size;
} poet_pfilter_slice;

static void poet_pfilter_slice_run(void* p) {
    poet_pfilter_slice* s = (poet_pfilter_slice*)p;
    char* dst = (char*)s->out;
    const char* src = (const char*)s->data;
    long long kept = 0;
    for (long long i = 0; i < s->len; ++i) {
        if (s->tramp(s->f, (long long)(src + (size_t)(s->start + i) * s->elem_size))) {
            memcpy(dst + (size_t)(s->start + kept) * s->elem_size,
                   src + (size_t)(s->start + i) * s->elem_size, s->elem_size);
            ++kept;
        }
    }
    s->kept = kept;
}

static void* poet_pfilter_common(void* data, long long len, void* out,
                                 long long* out_len,
                                 int (*tramp)(void*, long long), void* f,
                                 size_t elem_size) {
    if (len < POET_POOL_SIZE * 2) {
        /* small list: the filter is cheaper than the pool round trip;
           run it inline on the caller's thread */
        poet_pfilter_slice one;
        one.data = data;
        one.out = out;
        one.start = 0;
        one.len = len;
        one.kept = 0;
        one.tramp = tramp;
        one.f = f;
        one.elem_size = elem_size;
        poet_pfilter_slice_run(&one);
        *out_len = one.kept;
        return out;
    }
    /* big list: G disjoint slices filtered in parallel on the pool, then
       the partial results are compacted in order (each slice wrote its
       kept elements at its own start offset, so no cross-slice races) */
    int g = POET_BATCH_SLICES;
    long long chunk = (len + g - 1) / g;
    poet_pfilter_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    int used = 0;
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long slen = len - start;
        if (slen > chunk) slen = chunk;
        if (slen <= 0) break;
        slices[used].data = data;
        slices[used].out = out;
        slices[used].start = start;
        slices[used].len = slen;
        slices[used].kept = 0;
        slices[used].tramp = tramp;
        slices[used].f = f;
        slices[used].elem_size = elem_size;
        args[used] = &slices[used];
        ++used;
    }
    poet_pool_run_all(used, poet_pfilter_slice_run, args);
    /* compact: slice k's kept elements sit at [start, start+kept) but the
       final list must be dense, so move each slice's block down to the
       running total (memmove handles overlap) */
    char* base = (char*)out;
    long long total = 0;
    for (int k = 0; k < used; ++k) {
        if (slices[k].kept == 0) continue;
        if (slices[k].start != total) {
            memmove(base + (size_t)total * elem_size,
                    base + (size_t)slices[k].start * elem_size,
                    (size_t)slices[k].kept * elem_size);
        }
        total += slices[k].kept;
    }
    *out_len = total;
    return out;
}

static int poet_pfilter_i_tramp(void* f, long long ep) {
    __int128 v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(__int128))f)(v);
}

static poet_li poet_pfilter_i(void (*unused)(void*), poet_li* src,
                              int (*f)(__int128)) {
    (void)unused;
    poet_li out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = poet_xmalloc((size_t)out.cap * sizeof(__int128));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_i_tramp, (void*)f, sizeof(__int128));
    return out;
}

static int poet_pfilter_f_tramp(void* f, long long ep) {
    double v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(double))f)(v);
}

static poet_lf poet_pfilter_f(void (*unused)(void*), poet_lf* src,
                              int (*f)(double)) {
    (void)unused;
    poet_lf out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (double*)poet_xmalloc((size_t)out.cap * sizeof(double));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_f_tramp, (void*)f, sizeof(double));
    return out;
}

static int poet_pfilter_s_tramp(void* f, long long ep) {
    const char* v;
    memcpy(&v, (void*)ep, sizeof(v));
    return ((int (*)(const char*))f)(v);
}

static poet_ls poet_pfilter_s(void (*unused)(void*), poet_ls* src,
                              int (*f)(const char*)) {
    (void)unused;
    poet_ls out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (const char**)poet_xmalloc((size_t)out.cap * sizeof(const char*));
    poet_pfilter_common(src->data, src->len, out.data, &out.len,
                        poet_pfilter_s_tramp, (void*)f, sizeof(const char*));
    return out;
}

/* preduce with an Int-returning pure function over an Int list */
typedef struct {
    const __int128* data;
    long long start;
    long long len;
    __int128 (*f)(__int128, __int128);
    __int128 out;
} poet_preduce_ii_slice;

static void poet_preduce_ii_slice_run(void* p) {
    poet_preduce_ii_slice* s = (poet_preduce_ii_slice*)p;
    __int128 acc = s->data[s->start];
    for (long long i = 1; i < s->len; ++i) {
        acc = s->f(acc, s->data[s->start + i]);
    }
    s->out = acc;
}

static __int128 poet_preduce_ii(__int128 (*f)(__int128, __int128),
                                poet_li* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    if (src->len < POET_POOL_SIZE * 2) {
        /* small list: the fold is cheaper than the round trip */
        __int128 acc = src->data[0];
        for (long long i = 1; i < src->len; ++i) {
            acc = f(acc, src->data[i]);
        }
        return acc;
    }
    /* two-phase tree reduce: fold G disjoint slices in parallel, then
       combine the G partial results serially */
    int g = POET_BATCH_SLICES;
    long long chunk = (src->len + g - 1) / g;
    poet_preduce_ii_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        if (len <= 0) { g = k; break; }
        slices[k].data = src->data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    poet_pool_run_all(g, poet_preduce_ii_slice_run, args);
    __int128 acc = slices[0].out;
    for (int k = 1; k < g; ++k) {
        acc = f(acc, slices[k].out);
    }
    return acc;
}

/* ---- pmap/preduce kernels for Float and String element types ----
   Same shape as the ii pair: one worker thread per kernel call, deep-copied
   destination, pure function adapters supplied by the compiler. ---- */

typedef struct {
    const double* data;
    long long len;
    double* out;
    double (*f)(double);
} poet_pmap_ff_args;

typedef struct {
    const double* data;
    double* out;
    long long start;
    long long len;
    double (*f)(double);
} poet_pmap_ff_slice;

static void poet_pmap_ff_slice_run(void* p) {
    poet_pmap_ff_slice* s = (poet_pmap_ff_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}

static poet_lf poet_pmap_ff(void (*unused)(void*), poet_lf* src,
                            double (*f)(double)) {
    (void)unused;
    poet_lf out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (double*)poet_xmalloc((size_t)out.cap * sizeof(double));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                           : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_ff_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = src->data;
        slices[k].out = out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_ff_slice_run, args);
    } else {
        poet_pmap_ff_slice_run(&slices[0]);
    }
    return out;
}

typedef struct {
    const double* data;
    long long start;
    long long len;
    double part;
    double (*f)(double, double);
} poet_preduce_ff_slice;

static void poet_preduce_ff_slice_run(void* p) {
    poet_preduce_ff_slice* s = (poet_preduce_ff_slice*)p;
    double acc = s->data[s->start];
    for (long long i = 1; i < s->len; ++i) {
        acc = s->f(acc, s->data[s->start + i]);
    }
    s->part = acc;
}

static double poet_preduce_ff(double (*f)(double, double), poet_lf* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    if (src->len < POET_POOL_SIZE * 2) {
        double acc = src->data[0];
        for (long long i = 1; i < src->len; ++i) {
            acc = f(acc, src->data[i]);
        }
        return acc;
    }
    int g = POET_BATCH_SLICES;
    long long chunk = (src->len + g - 1) / g;
    poet_preduce_ff_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    int used = 0;
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        if (len <= 0) break;
        slices[used].data = src->data;
        slices[used].start = start;
        slices[used].len = len;
        slices[used].part = 0;
        slices[used].f = f;
        args[used] = &slices[used];
        ++used;
    }
    poet_pool_run_all(used, poet_preduce_ff_slice_run, args);
    double acc = slices[0].part;
    for (int k = 1; k < used; ++k) {
        acc = f(acc, slices[k].part);
    }
    return acc;
}

/* String kernels: the mapped function returns a scratch-pool pointer, and
   the result list's data points into that pool. String lists are the one
   place where the pool is shared between threads, so the kernel builds on
   the parent's pool after the task joined (all pool writes happen on one
   thread). */
typedef struct {
    const char* const* data;
    long long len;
    const char** out;
    const char* (*f)(const char*);
} poet_pmap_ss_args;

typedef struct {
    const char* const* data;
    const char** out;
    long long start;
    long long len;
    const char* (*f)(const char*);
} poet_pmap_ss_slice;

static void poet_pmap_ss_slice_run(void* p) {
    poet_pmap_ss_slice* s = (poet_pmap_ss_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        /* copy into caller-lifetime memory: the worker's scratch is
           reclaimed after every pool task */
        s->out[s->start + i] = poet_gcopy_str(s->f(s->data[s->start + i]));
    }
}

static poet_ls poet_pmap_ss(void (*unused)(void*), poet_ls* src,
                            const char* (*f)(const char*)) {
    (void)unused;
    poet_ls out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (const char**)poet_xmalloc((size_t)out.cap * sizeof(const char*));
    if (src->len > 0) {
        int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                               : (int)((src->len + 1) / 2);
        if (g < 1) g = 1;
        long long chunk = (src->len + g - 1) / g;
        poet_pmap_ss_slice slices[POET_BATCH_SLICES];
        void* args[POET_BATCH_SLICES];
        for (int k = 0; k < g; ++k) {
            long long start = (long long)k * chunk;
            long long len = src->len - start;
            if (len > chunk) len = chunk;
            slices[k].data = src->data;
            slices[k].out = out.data;
            slices[k].start = start;
            slices[k].len = len;
            slices[k].f = f;
            args[k] = &slices[k];
        }
        if (g > 1) {
            poet_pool_run_all(g, poet_pmap_ss_slice_run, args);
        } else {
            poet_pmap_ss_slice_run(&slices[0]);
        }
        /* results were copied to caller-lifetime memory inside the
           slice run, so nothing here points into worker scratch */
    }
    return out;
}

static const char* poet_preduce_ss(const char* (*f)(const char*, const char*),
                                   poet_ls* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    const char* acc = src->data[0];
    for (long long i = 1; i < src->len; ++i) {
        acc = f(acc, src->data[i]);
    }
    return acc;
}


typedef struct {
    __int128 x;
    __int128 y;
} poet_s_point;

typedef struct { long long len; long long cap; poet_s_point* data; } poet_lst_point;

static void poet_ensure_cap_st_point(poet_lst_point* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_agrow(l->data, (size_t)l->cap * sizeof(poet_s_point), (size_t)cap * sizeof(poet_s_point));
    l->cap = cap;
}
static void poet_push_st_point(poet_lst_point* l, poet_s_point v) {
    poet_ensure_cap_st_point(l, l->len + 1);
    l->data[l->len++] = v;
}
static poet_s_point poet_pop_st_point(poet_lst_point* l) {
    if (l->len == 0) {
        fprintf(stderr, "runtime error: pop from an empty list\n");
        exit(1);
    }
    return l->data[--l->len];
}
static void poet_insert_st_point(poet_lst_point* l, long long i, poet_s_point v) {
    if (i < 0 || i > l->len) poet_dyn_oob(i, l->len);
    poet_ensure_cap_st_point(l, l->len + 1);
    memmove(l->data + i + 1, l->data + i, (size_t)(l->len - i) * sizeof(poet_s_point));
    l->data[i] = v;
    l->len++;
}
static poet_s_point poet_remove_st_point(poet_lst_point* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    poet_s_point v = l->data[i];
    memmove(l->data + i, l->data + i + 1, (size_t)(l->len - i - 1) * sizeof(poet_s_point));
    l->len--;
    return v;
}
static poet_s_point poet_dyn_set_st_point(poet_lst_point* l, long long i, poet_s_point v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
    return v;
}
static poet_s_point poet_dyn_get_st_point(const poet_lst_point* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return l->data[i];
}
static poet_s_point* poet_dyn_at_st_point(poet_lst_point* l, long long i) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    return &l->data[i];
}
static poet_lst_point poet_copy_st_point(const poet_lst_point* src) {
    poet_lst_point d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = poet_xmalloc((size_t)d.cap * sizeof(poet_s_point));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(poet_s_point));
    return d;
}
static poet_lst_point poet_gcopy_st_point(const poet_lst_point* src) {
    poet_lst_point d;
    d.len = src->len;
    d.cap = src->len > 0 ? src->len : 4;
    d.data = (poet_s_point*)poet_galloc((size_t)d.cap * sizeof(poet_s_point));
    if (src->len > 0) memcpy(d.data, src->data, (size_t)src->len * sizeof(poet_s_point));
    return d;
}
typedef struct { const poet_s_point* data; poet_s_point* out; long long start; long long len; poet_s_point (*f)(poet_s_point); } poet_pmap_st_point_slice;
static void poet_pmap_st_point_slice_run(void* p) {
    poet_pmap_st_point_slice* s = (poet_pmap_st_point_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}
static poet_lst_point poet_pmap_st_point(void (*unused)(void*), poet_lst_point* src, poet_s_point (*f)(poet_s_point)) {
    (void)unused;
    poet_lst_point out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (poet_s_point*)poet_xmalloc((size_t)out.cap * sizeof(poet_s_point));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                       : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_st_point_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = src->data;
        slices[k].out = out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_st_point_slice_run, args);
    } else {
        poet_pmap_st_point_slice_run(&slices[0]);
    }
    return out;
}
static int poet_pfilter_st_point_tramp(void* fp, long long ep) {
    poet_s_point v;
    memcpy(&v, (void*)ep, sizeof(poet_s_point));
    return ((int (*)(poet_s_point))fp)(v);
}
static poet_lst_point poet_pfilter_st_point(void (*unused)(void*), poet_lst_point* src, int (*f)(poet_s_point)) {
    (void)unused;
    poet_lst_point out;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (poet_s_point*)poet_xmalloc((size_t)out.cap * sizeof(poet_s_point));
    poet_pfilter_common(src->data, src->len, out.data, &out.len, poet_pfilter_st_point_tramp, (void*)f, sizeof(poet_s_point));
    return out;
}
typedef struct { const poet_s_point* data; long long start; long long len; poet_s_point part; poet_s_point (*f)(poet_s_point, poet_s_point); } poet_preduce_st_point_slice;
static void poet_preduce_st_point_slice_run(void* p) {
    poet_preduce_st_point_slice* s = (poet_preduce_st_point_slice*)p;
    poet_s_point acc = s->data[s->start];
    for (long long i = 1; i < s->len; ++i) {
        acc = s->f(acc, s->data[s->start + i]);
    }
    s->part = acc;
}
static poet_s_point poet_preduce_st_point(poet_s_point (*f)(poet_s_point, poet_s_point), poet_lst_point* src) {
    if (src->len == 0) {
        fprintf(stderr, "runtime error: preduce of an empty list\n");
        exit(1);
    }
    if (src->len < POET_POOL_SIZE * 2) {
        poet_s_point acc = src->data[0];
        for (long long i = 1; i < src->len; ++i) {
            acc = f(acc, src->data[i]);
        }
        return acc;
    }
    int g = POET_BATCH_SLICES;
    long long chunk = (src->len + g - 1) / g;
    poet_preduce_st_point_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    int used = 0;
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        if (len <= 0) break;
        slices[used].data = src->data;
        slices[used].start = start;
        slices[used].len = len;
        memset(&slices[used].part, 0, sizeof(poet_s_point));
        slices[used].f = f;
        args[used] = &slices[used];
        ++used;
    }
    poet_pool_run_all(used, poet_preduce_st_point_slice_run, args);
    poet_s_point acc;
    memcpy(&acc, &slices[0].part, sizeof(acc));
    for (int k = 1; k < used; ++k) {
        acc = f(acc, slices[k].part);
    }
    return acc;
}


static poet_lst_point pts = { 0LL, 0LL, (void*)0 };
static poet_ls tags = { 0LL, 0LL, (void*)0 };
static const char* report;
static poet_li ys = { 0LL, 0LL, (void*)0 };

static poet_s_point mk(__int128);
static __int128 yOf(poet_s_point);
static const char* label(poet_s_point);
static const char* jw(const char*, __int128);
static poet_s_point poet_map_fn_mk(
    __int128 v) {
    return mk(v);
}
static __int128 poet_map_fn_yOf(
    poet_s_point v) {
    return yOf(v);
}
static const char* poet_map_fn_label(
    poet_s_point v) {
    return label(v);
}
static const char* poet_reduce_fn_jw(
    const char* a, __int128 b) {
    return jw(a, b);
}
typedef struct { const poet_s_point* data; const char** out; long long start; long long len; const char* (*f)(poet_s_point); } poet_pmap_mix_label_slice;
static void poet_pmap_mix_label_slice_run(void* p) {
    poet_pmap_mix_label_slice* s = (poet_pmap_mix_label_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = poet_gcopy_str(
            s->f(s->data[s->start + i]));
    }
}
static poet_ls poet_pmap_mix_label(
        void (*unused)(void*), poet_lst_point* src, const char* (*f)(poet_s_point)) {
    (void)unused;
    poet_ls out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (const char**)poet_xmalloc(
        (size_t)out.cap * sizeof(const char*));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                       : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_mix_label_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = (const poet_s_point*)src->data;
        slices[k].out = (const char**)out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_mix_label_slice_run, args);
    } else {
        poet_pmap_mix_label_slice_run(&slices[0]);
    }
    return out;
}
typedef struct { const __int128* data; poet_s_point* out; long long start; long long len; poet_s_point (*f)(__int128); } poet_pmap_mix_mk_slice;
static void poet_pmap_mix_mk_slice_run(void* p) {
    poet_pmap_mix_mk_slice* s = (poet_pmap_mix_mk_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}
static poet_lst_point poet_pmap_mix_mk(
        void (*unused)(void*), poet_li* src, poet_s_point (*f)(__int128)) {
    (void)unused;
    poet_lst_point out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (poet_s_point*)poet_xmalloc(
        (size_t)out.cap * sizeof(poet_s_point));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                       : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_mix_mk_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = (const __int128*)src->data;
        slices[k].out = (poet_s_point*)out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_mix_mk_slice_run, args);
    } else {
        poet_pmap_mix_mk_slice_run(&slices[0]);
    }
    return out;
}
typedef struct { const poet_s_point* data; __int128* out; long long start; long long len; __int128 (*f)(poet_s_point); } poet_pmap_mix_yOf_slice;
static void poet_pmap_mix_yOf_slice_run(void* p) {
    poet_pmap_mix_yOf_slice* s = (poet_pmap_mix_yOf_slice*)p;
    for (long long i = 0; i < s->len; ++i) {
        s->out[s->start + i] = s->f(s->data[s->start + i]);
    }
}
static poet_li poet_pmap_mix_yOf(
        void (*unused)(void*), poet_lst_point* src, __int128 (*f)(poet_s_point)) {
    (void)unused;
    poet_li out;
    out.len = src->len;
    out.cap = src->len > 0 ? src->len : 4;
    out.data = (__int128*)poet_xmalloc(
        (size_t)out.cap * sizeof(__int128));
    if (src->len == 0) {
        return out;
    }
    int g = src->len >= POET_BATCH_SLICES ? POET_BATCH_SLICES
                                       : (int)((src->len + 1) / 2);
    if (g < 1) g = 1;
    long long chunk = (src->len + g - 1) / g;
    poet_pmap_mix_yOf_slice slices[POET_BATCH_SLICES];
    void* args[POET_BATCH_SLICES];
    for (int k = 0; k < g; ++k) {
        long long start = (long long)k * chunk;
        long long len = src->len - start;
        if (len > chunk) len = chunk;
        slices[k].data = (const poet_s_point*)src->data;
        slices[k].out = (__int128*)out.data;
        slices[k].start = start;
        slices[k].len = len;
        slices[k].f = f;
        args[k] = &slices[k];
    }
    if (g > 1) {
        poet_pool_run_all(g, poet_pmap_mix_yOf_slice_run, args);
    } else {
        poet_pmap_mix_yOf_slice_run(&slices[0]);
    }
    return out;
}
static const char* poet_preduce_mix_jw(
        const char* (*f)(const char*, __int128), poet_li* src) {
    if (src->len == 0) {
        fprintf(stderr, "preduce over an empty list\n");
        exit(1);
    }
    const char* acc = "";
    for (long long i = 0; i < src->len; ++i) {
        acc = f(acc, src->data[i]);
    }
    return acc;
}

poet_s_point mk(__int128 x) {
    poet_s_point q = (poet_s_point){ x, (x * x) };
    return q;
}

__int128 yOf(poet_s_point p) {
    return (p).y;
}

const char* label(poet_s_point p) {
    return poet_str_concat(poet_str_concat(poet_str_concat(poet_str_concat("(", poet_str_from_i128((p).x)), ", "), poet_str_from_i128((p).y)), ")");
}

const char* jw(const char* a, __int128 b) {
    return poet_str_concat(poet_str_concat(a, " "), b);
}

void poet_run(void) {
    poet_li __lit1 = { 3LL, 3LL, (void*)0 };
    static const __int128 __litdata1[] = { 3LL, 5LL, 9LL };
    __lit1.data = (__int128*)__litdata1;
    pts = poet_pmap_mix_mk((void(*)(void*))0, &__lit1, poet_map_fn_mk);
    tags = poet_pmap_mix_label((void(*)(void*))0, &pts, poet_map_fn_label);
    report = poet_preduce_mix_jw(poet_reduce_fn_jw, &tags);
    ys = poet_pmap_mix_yOf((void(*)(void*))0, &pts, poet_map_fn_yOf);
    poet_log_i128(poet_dyn_get_i(&ys, 0LL));
    poet_log_str(report);
    return;
}

#ifndef POET_NO_MAIN
int main(void) {
    poet_run();
    return 0;
}
#endif
