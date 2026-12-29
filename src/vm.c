/* The bytecode virtual machine and its runtime. */
#include "oxy.h"
#include <math.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#include <conio.h>
#else
#include <termios.h>
#include <unistd.h>
#include <signal.h>
#include <pthread.h>
#include <sys/select.h>
#endif

#define MAIN_SLOTS (8 * 1000 * 1000)
#define WORKER_SLOTS (1 << 20)
#define MAX_DEPTH 1000000
#define MAX_THREADS 64

typedef union { int64_t i; double f; } Slot;
typedef struct { const Func *fn; const Ins *ip; int64_t fp; int dst; } Frame;
typedef struct {
    const Module *m;
    Slot *mem; int64_t size;
    Frame *frames; int depth, cap;
    uint64_t rng;
    int nest; bool worker;
} Ctx;

static void die(const char *msg, int line) {
    fflush(stdout);
    if (line < 0) fprintf(stderr, "panic: %s (in a parallel sum)\n", msg);
    else fprintf(stderr, "panic: %s (line %d)\n", msg, line);
    fflush(stderr);
    _Exit(101);
}

/* ---- terminal ---- */
#ifdef _WIN32
static void term_init(void) {
    static int on; if (on) return; on = 1;
    HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE); DWORD m;
    if (GetConsoleMode(h, &m)) SetConsoleMode(h, m | 4);      /* ANSI escapes */
}
static int64_t read_key(void) {
    term_init(); fflush(stdout);
    if (!_kbhit()) return 0;
    int c = _getch();
    if (c == 0 || c == 224) { c = _getch(); return c == 72 ? 1 : c == 80 ? 2 : c == 75 ? 3 : c == 77 ? 4 : 0; }
    return c;
}
static void sleep_ms(int64_t ms) { fflush(stdout); if (ms > 0) Sleep(ms > 0x7fffffff ? 0x7fffffff : (DWORD)ms); }
static int cpu_count(void) { SYSTEM_INFO s; GetSystemInfo(&s); return (int)s.dwNumberOfProcessors; }
typedef HANDLE Thread;
#define THREAD_FN static DWORD WINAPI
static bool thread_start(Thread *t, DWORD (WINAPI *f)(void *), void *arg) { *t = CreateThread(0, 0, f, arg, 0, 0); return *t != NULL; }
static void thread_join(Thread t) { WaitForSingleObject(t, INFINITE); CloseHandle(t); }
#else
static struct termios saved;
static void restore(void) { tcsetattr(0, TCSANOW, &saved); }
static void on_signal(int s) { restore(); _Exit(128 + s); }
static void term_init(void) {
    static int on; if (on) return; on = 1;
    if (tcgetattr(0, &saved)) return;
    struct termios t = saved; t.c_lflag &= ~(ICANON | ECHO);
    tcsetattr(0, TCSANOW, &t);
    atexit(restore); signal(SIGINT, on_signal); signal(SIGTERM, on_signal);
}
static int read_byte(void) {
    fd_set f; FD_ZERO(&f); FD_SET(0, &f);
    struct timeval tv = {0, 0}; unsigned char c;
    if (select(1, &f, 0, 0, &tv) <= 0 || read(0, &c, 1) != 1) return 0;
    return c;
}
static int64_t read_key(void) {
    term_init(); fflush(stdout);
    int c = read_byte();
    if (c != 27) return c;
    if (read_byte() != '[') return 27;
    c = read_byte();
    return c == 'A' ? 1 : c == 'B' ? 2 : c == 'D' ? 3 : c == 'C' ? 4 : 0;
}
static void sleep_ms(int64_t ms) {
    fflush(stdout);
    if (ms > 0) { struct timespec t = {ms / 1000, (ms % 1000) * 1000000}; nanosleep(&t, 0); }
}
static int cpu_count(void) { return (int)sysconf(_SC_NPROCESSORS_ONLN); }
typedef pthread_t Thread;
#define THREAD_FN static void *
static bool thread_start(Thread *t, void *(*f)(void *), void *arg) { return !pthread_create(t, 0, f, arg); }
static void thread_join(Thread t) { pthread_join(t, 0); }
#endif

static void run(Ctx *c, const Func *fn, const Ins *ip, int64_t fp);

/* ---- parallel loops ---- */
typedef struct {
    Ctx ctx; Thread thread;
    const Func *fn; const Ins *body; const Par *par;
    int64_t fp, lo; uint64_t count, chunk, *next;
} Worker;

static void work(Worker *w) {
    for (;;) {
        uint64_t at = __atomic_fetch_add(w->next, w->chunk, __ATOMIC_RELAXED);
        if (at >= w->count) return;
        uint64_t end = w->count - at < w->chunk ? w->count : at + w->chunk;
        for (; at < end; at++) {
            w->ctx.mem[w->fp + w->par->var].i = (int64_t)((uint64_t)w->lo + at);
            run(&w->ctx, w->fn, w->body, w->fp);
        }
    }
}
THREAD_FN worker_main(void *arg) { work(arg); return 0; }

static int thread_count(void) {
    const char *env = getenv("OXY_THREADS");
    int n = env ? atoi(env) : cpu_count();
    return n < 1 ? 1 : n > MAX_THREADS ? MAX_THREADS : n;
}

static void parallel(Ctx *c, const Func *fn, const Ins *ip, int64_t fp) {
    const Par *p = &c->m->pars[ip->c];
    const Ins *body = ip + 1;
    int64_t lo = c->mem[fp + ip->a].i, hi = c->mem[fp + ip->b].i;
    if (hi <= lo) return;
    uint64_t count = (uint64_t)hi - (uint64_t)lo;
    int nt = c->worker ? 1 : thread_count();
    if ((uint64_t)nt > count) nt = (int)count;
    if (nt == 1) {                 /* serial: also used for loops reached from inside another */
        if (++c->nest > 1000) die("stack overflow", ip->line);
        for (int64_t i = lo; i < hi; i++) { c->mem[fp + p->var].i = i; run(c, fn, body, fp); }
        c->nest--;
        return;
    }
    int64_t used = fp + fn->nslots;
    uint64_t next = 0, chunk = count / ((uint64_t)nt * 64);
    if (!chunk) chunk = 1;
    Worker *w = xalloc(nt * sizeof *w);
    int started = 0;
    for (int t = 0; t < nt; t++) {
        /* each worker gets a private copy of the stack, so addresses stay valid and nothing is shared */
        Ctx x = {.m = c->m, .size = used + WORKER_SLOTS, .worker = true, .rng = c->rng ^ ((uint64_t)(t + 1) * 0x9E3779B97F4A7C15u)};
        x.mem = xalloc((size_t)x.size * sizeof(Slot));
        memcpy(x.mem, c->mem, (size_t)used * sizeof(Slot));
        for (int k = 0; k < p->nsums; k++) x.mem[fp + p->slot[k]].i = 0;   /* also 0.0 */
        w[t] = (Worker){.ctx = x, .fn = fn, .body = body, .par = p, .fp = fp, .lo = lo, .count = count, .chunk = chunk, .next = &next};
    }
    while (started < nt - 1 && thread_start(&w[started].thread, worker_main, &w[started])) started++;
    work(&w[nt - 1]);
    for (int t = 0; t < started; t++) thread_join(w[t].thread);
    for (int t = 0; t < nt; t++) {
        for (int k = 0; k < p->nsums; k++) {
            Slot *to = &c->mem[fp + p->slot[k]], from = w[t].ctx.mem[fp + p->slot[k]];
            if (p->is_float[k]) to->f += from.f;
            else if (__builtin_add_overflow(to->i, from.i, &to->i)) die("integer overflow", -1);
        }
        free(w[t].ctx.mem); free(w[t].ctx.frames);
    }
    free(w);
}

/* ---- superinstructions ---- */
/* Made in memory just before running, never stored in .ogb files. Each one does the work of
   two or three neighbouring instructions. The later ones stay in place, so jumps to them still work. */
#define SUPER(X) X(JLT) X(JLE) X(JGT) X(JGE) X(JEQ) X(JNE) X(KJLT) X(KJLE) X(KJGT) X(KJGE) X(KJEQ) X(KJNE) X(KADD) X(KSUB) X(KMUL) X(KMOD)
enum { OP_FIRST_SUPER = OP_COUNT - 1,
#define X(n) OP_##n,
    SUPER(X)
#undef X
};

static void fuse(const Module *m) {
    for (int f = 0; f < m->nfuncs; f++) {
        Ins *code = m->funcs[f].code;
        int n = m->funcs[f].ncode;
        for (int i = 0; i + 1 < n; i++) {
            Ins *x = &code[i];
            bool branch = i + 2 < n && x[1].op != OP_CONST && x[2].op == OP_JZ && x[2].a == x[1].a;
            if (x->op == OP_CONST) {                       /* constant used as the right operand */
                if (x[1].c != x->a) continue;
                switch (x[1].op) {
                case OP_ADD: x->op = OP_KADD; break;
                case OP_SUB: x->op = OP_KSUB; break;
                case OP_MUL: x->op = OP_KMUL; break;
                case OP_MOD: x->op = OP_KMOD; break;
                case OP_LT: if (branch) x->op = OP_KJLT; break;
                case OP_LE: if (branch) x->op = OP_KJLE; break;
                case OP_GT: if (branch) x->op = OP_KJGT; break;
                case OP_GE: if (branch) x->op = OP_KJGE; break;
                case OP_EQ: if (branch) x->op = OP_KJEQ; break;
                case OP_NE: if (branch) x->op = OP_KJNE; break;
                }
            } else if (x[1].op == OP_JZ && x[1].a == x->a) {   /* compare, then jump if false */
                switch (x->op) {
                case OP_LT: x->op = OP_JLT; break;
                case OP_LE: x->op = OP_JLE; break;
                case OP_GT: x->op = OP_JGT; break;
                case OP_GE: x->op = OP_JGE; break;
                case OP_EQ: x->op = OP_JEQ; break;
                case OP_NE: x->op = OP_JNE; break;
                }
            }
        }
    }
}

/* ---- interpreter ---- */
/* Runs from `ip` until the function it started in returns, or until PAREND. */
static void run(Ctx *c, const Func *fn, const Ins *ip, int64_t fp) {
    static const void *const table[] = {
#define X(n, k) &&L_##n,
        OPCODES(X)
#undef X
#define X(n) &&L_##n,
        SUPER(X)
#undef X
    };
    const Module *m = c->m;
    Slot *mem = c->mem, *s = mem + fp;
    const Ins *x;
    int base = c->depth;

#define NEXT do { x = ip++; goto *table[x->op]; } while (0)
#define A s[x->a]
#define B s[x->b]
#define C s[x->c]
#define CHECK(cond, msg) if (__builtin_expect(!(cond), 0)) die(msg, x->line)
#define ARITH(name, builtin) L_##name: { int64_t r; CHECK(!builtin(B.i, C.i, &r), "integer overflow"); A.i = r; } NEXT;
#define BINF(name, expr) L_##name: A.f = expr; NEXT;
#define CMP(name, expr) L_##name: A.i = expr; NEXT;
#define SMALL ((((uint64_t)B.i | (uint64_t)C.i) >> 32) == 0)   /* 32-bit divide is much faster */
#define RANGE(addr, n) CHECK((uint64_t)(addr) <= (uint64_t)(c->size - (n)), "bad address")

    NEXT;
L_CONST: A.i = m->consts[x->b]; NEXT;
L_JLT: { bool t = B.i < C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_JLE: { bool t = B.i <= C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_JGT: { bool t = B.i > C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_JGE: { bool t = B.i >= C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_JEQ: { bool t = B.i == C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_JNE: { bool t = B.i != C.i; A.i = t; ip = t ? ip + 1 : fn->code + ip->b; } NEXT;
L_KJLT: { A.i = m->consts[x->b]; x = ip; bool t = B.i < C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KJLE: { A.i = m->consts[x->b]; x = ip; bool t = B.i <= C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KJGT: { A.i = m->consts[x->b]; x = ip; bool t = B.i > C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KJGE: { A.i = m->consts[x->b]; x = ip; bool t = B.i >= C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KJEQ: { A.i = m->consts[x->b]; x = ip; bool t = B.i == C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KJNE: { A.i = m->consts[x->b]; x = ip; bool t = B.i != C.i; A.i = t; ip = t ? ip + 2 : fn->code + ip[1].b; } NEXT;
L_KADD: { A.i = m->consts[x->b]; x = ip++; int64_t r; CHECK(!__builtin_add_overflow(B.i, C.i, &r), "integer overflow"); A.i = r; } NEXT;
L_KSUB: { A.i = m->consts[x->b]; x = ip++; int64_t r; CHECK(!__builtin_sub_overflow(B.i, C.i, &r), "integer overflow"); A.i = r; } NEXT;
L_KMUL: { A.i = m->consts[x->b]; x = ip++; int64_t r; CHECK(!__builtin_mul_overflow(B.i, C.i, &r), "integer overflow"); A.i = r; } NEXT;
L_KMOD: A.i = m->consts[x->b]; x = ip++; goto L_MOD;
L_MOV: A = B; NEXT;
L_COPY: memmove(&A, &B, (size_t)x->c * sizeof(Slot)); NEXT;
    ARITH(ADD, __builtin_add_overflow)
    ARITH(SUB, __builtin_sub_overflow)
    ARITH(MUL, __builtin_mul_overflow)
L_DIV: CHECK(C.i != 0, "division by zero"); CHECK(!(C.i == -1 && B.i == INT64_MIN), "integer overflow"); A.i = SMALL ? (int64_t)((uint32_t)B.i / (uint32_t)C.i) : B.i / C.i; NEXT;
L_MOD: CHECK(C.i != 0, "division by zero"); A.i = SMALL ? (int64_t)((uint32_t)B.i % (uint32_t)C.i) : C.i == -1 ? 0 : B.i % C.i; NEXT;
    BINF(FADD, B.f + C.f) BINF(FSUB, B.f - C.f) BINF(FMUL, B.f * C.f) BINF(FDIV, B.f / C.f)
L_FNEG: A.f = -B.f; NEXT;
    CMP(EQ, B.i == C.i) CMP(NE, B.i != C.i) CMP(LT, B.i < C.i) CMP(LE, B.i <= C.i) CMP(GT, B.i > C.i) CMP(GE, B.i >= C.i)
    CMP(FEQ, B.f == C.f) CMP(FNE, B.f != C.f) CMP(FLT, B.f < C.f) CMP(FLE, B.f <= C.f) CMP(FGT, B.f > C.f) CMP(FGE, B.f >= C.f)
L_NOT: A.i = !B.i; NEXT;
L_INC: A.i = (int64_t)((uint64_t)A.i + 1); NEXT;
L_JMP: ip = fn->code + x->a; NEXT;
L_JZ: if (!A.i) ip = fn->code + x->b; NEXT;
L_JNZ: if (A.i) ip = fn->code + x->b; NEXT;
L_LDX: CHECK((uint64_t)C.i < (uint64_t)x->d, "index out of bounds"); A = s[x->b + C.i]; NEXT;
L_STX: CHECK((uint64_t)B.i < (uint64_t)x->d, "index out of bounds"); s[x->a + B.i] = C; NEXT;
L_CHK: CHECK((uint64_t)A.i < (uint64_t)x->b, "index out of bounds"); NEXT;
L_LEA: A.i = fp + x->b; NEXT;
L_ELEM: A.i = (int64_t)((uint64_t)B.i + (uint64_t)C.i * (uint64_t)x->d); NEXT;
L_ADDK: A.i = (int64_t)((uint64_t)B.i + (uint64_t)x->c); NEXT;
L_LOAD: { uint64_t at = (uint64_t)B.i + (uint64_t)x->c; RANGE(at, x->d); memmove(&A, mem + at, (size_t)x->d * sizeof(Slot)); } NEXT;
L_STORE: { uint64_t at = (uint64_t)A.i + (uint64_t)x->b; RANGE(at, x->d); memmove(mem + at, &C, (size_t)x->d * sizeof(Slot)); } NEXT;
L_FILL: for (int64_t i = 0; i < x->c; i++) memmove(&A + i * x->d, &B, (size_t)x->d * sizeof(Slot)); NEXT;
L_CALL: {
        const Func *g = &m->funcs[x->a];
        int64_t nfp = fp + fn->nslots;
        CHECK(nfp + g->nslots <= c->size && c->depth < MAX_DEPTH, "stack overflow");
        memcpy(mem + nfp, &B, (size_t)g->nparams * sizeof(Slot));
        c->frames = grow(c->frames, c->depth, &c->cap, sizeof(Frame));
        c->frames[c->depth++] = (Frame){fn, ip, fp, x->c};
        fn = g; ip = g->code; fp = nfp; s = mem + fp;
    } NEXT;
L_RET: {
        if (c->depth == base) return;
        Frame f = c->frames[--c->depth];
        if (x->b) memmove(mem + f.fp + f.dst, &A, (size_t)x->b * sizeof(Slot));
        fn = f.fn; ip = f.ip; fp = f.fp; s = mem + fp;
    } NEXT;
L_UNREACH: die("unreachable", x->line);
L_ITOF: A.f = (double)B.i; NEXT;
L_FTOI: CHECK(B.f >= -9223372036854775808.0 && B.f < 9223372036854775808.0, "float does not fit in int"); A.i = (int64_t)B.f; NEXT;
L_SQRT: A.f = sqrt(B.f); NEXT;
L_PRINT:
    if (x->b == PRINT_INT) printf("%" PRId64, A.i);
    else if (x->b == PRINT_FLOAT) printf("%.15g", A.f);
    else if (x->b == PRINT_BOOL) fputs(A.i ? "true" : "false", stdout);
    else { CHECK((uint64_t)A.i < (uint64_t)m->nstrs, "bad string"); fputs(m->strs[A.i], stdout); }
    NEXT;
L_SPACE: putchar(' '); NEXT;
L_NL: putchar('\n'); NEXT;
L_KEY: A.i = read_key(); NEXT;
L_SLEEP: sleep_ms(A.i); NEXT;
L_RANDOM: {
        CHECK(B.i > 0, "random() needs a positive number");
        uint64_t r = c->rng; r ^= r << 13; r ^= r >> 7; r ^= r << 17; c->rng = r;
        A.i = (int64_t)(r % (uint64_t)B.i);
    } NEXT;
L_CLEAR: term_init(); fputs("\033[2J\033[H", stdout); NEXT;
L_HOME: fputs("\033[H", stdout); NEXT;
L_PAR: parallel(c, fn, x, fp); ip = fn->code + m->pars[x->c].end; NEXT;
L_PAREND: return;
}

int vm_run(const Module *m) {
    const char *seed = getenv("OXY_SEED");
    Ctx c = {.m = m, .size = MAIN_SLOTS};
    c.rng = (seed ? strtoull(seed, 0, 10) : (uint64_t)time(0)) | 1;
    const Func *f = &m->funcs[m->main];
    if (f->nslots > c.size) die("stack overflow", 0);
    c.mem = xalloc((size_t)c.size * sizeof(Slot));
    fuse(m);
    run(&c, f, f->code, 0);
    fflush(stdout);
    free(c.mem); free(c.frames);
    return 0;
}
