#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define POET_STRBUF_SIZE 1048576

static char poet_strbuf[POET_STRBUF_SIZE];
static size_t poet_strbuf_len = 0;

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

static void* poet_xmalloc(size_t n) {
    void* p = malloc(n);
    if (p == NULL) {
        fprintf(stderr, "runtime error: out of memory\n");
        exit(1);
    }
    return p;
}

static void* poet_xrealloc(void* p, size_t n) {
    void* q = realloc(p, n);
    if (q == NULL) {
        fprintf(stderr, "runtime error: out of memory\n");
        exit(1);
    }
    return q;
}

static char* poet_str_concat(const char* a, const char* b) {
    size_t la = strlen(a), lb = strlen(b);
    if (la + lb + 1 > POET_STRBUF_SIZE - poet_strbuf_len) {
        fprintf(stderr, "runtime error: string scratch buffer overflow\n");
        exit(1);
    }
    char* dst = poet_strbuf + poet_strbuf_len;
    memcpy(dst, a, la);
    memcpy(dst + la, b, lb);
    dst[la + lb] = 0;
    poet_strbuf_len += la + lb + 1;
    return dst;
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

static __int128 poet_at(const __int128* a, long long i, long long n) {
    if (i < 0 || i >= n) {
        fprintf(stderr, "runtime error: index %lld out of bounds (length %lld)\n", i, n);
        exit(1);
    }
    return a[i];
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
    l->data = poet_xrealloc(l->data, (size_t)cap * sizeof(__int128));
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
static void poet_dyn_set_i(poet_li* l, long long i, __int128 v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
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

static void poet_ensure_cap_f(poet_lf* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_xrealloc(l->data, (size_t)cap * sizeof(double));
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
static void poet_dyn_set_f(poet_lf* l, long long i, double v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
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

static void poet_ensure_cap_s(poet_ls* l, long long want) {
    if (l->cap >= want) return;
    long long cap = l->cap ? l->cap : 4;
    while (cap < want) cap *= 2;
    l->data = poet_xrealloc(l->data, (size_t)cap * sizeof(char*));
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
static void poet_dyn_set_s(poet_ls* l, long long i, const char* v) {
    if (i < 0 || i >= l->len) poet_dyn_oob(i, l->len);
    l->data[i] = v;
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
    size_t need = (size_t)(end - start) + 1;
    if (need + 1 > POET_STRBUF_SIZE - poet_strbuf_len) {
        fprintf(stderr, "runtime error: string scratch buffer overflow\n");
        exit(1);
    }
    char* dst = poet_strbuf + poet_strbuf_len;
    memcpy(dst, s + start, (size_t)(end - start));
    dst[end - start] = 0;
    poet_strbuf_len += (size_t)(end - start) + 1;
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
    if (need + 1 > POET_STRBUF_SIZE - poet_strbuf_len) {
        fprintf(stderr, "runtime error: string scratch buffer overflow\n");
        exit(1);
    }
    char* dst = poet_strbuf + poet_strbuf_len;
    size_t w = 0;
    if (v < 0) {
        dst[w++] = '-';
    }
    while (pos > 0) {
        dst[w++] = tmp[--pos];
    }
    dst[w] = 0;
    poet_strbuf_len += w + 1;
    return dst;
}

static char* poet_str_from_float(double v) {
    if (POET_STRBUF_SIZE - poet_strbuf_len < 40) {
        fprintf(stderr, "runtime error: string scratch buffer overflow\n");
        exit(1);
    }
    char* dst = poet_strbuf + poet_strbuf_len;
    snprintf(dst, 40, "%g", v);
    size_t n = strlen(dst);
    poet_strbuf_len += n + 1;
    return dst;
}

static char* poet_str_from_bool(int v) {
    if (POET_STRBUF_SIZE - poet_strbuf_len < 7) {
        fprintf(stderr, "runtime error: string scratch buffer overflow\n");
        exit(1);
    }
    char* dst = poet_strbuf + poet_strbuf_len;
    if (v) {
        memcpy(dst, "true", 5);
    } else {
        memcpy(dst, "false", 6);
    }
    poet_strbuf_len += v ? 5 : 6;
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


static __int128 count = 0LL;

int main(void) {
    for (__int128 i = 0LL; i < 500000LL; ++i) {
        count = (count + (i * i));
    }
    poet_log_i128(count);
    return 0;
}
