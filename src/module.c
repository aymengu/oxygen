/* Bytecode file (.ogb) reading, writing, verification and disassembly. */
#include "oxy.h"

static const char MAGIC[8] = "OXYBC\0\0\1";   /* last byte is the format version */
static const char *names[] = {
#define X(n, k) #n,
    OPCODES(X)
#undef X
};
static const char *kinds[] = {
#define X(n, k) k,
    OPCODES(X)
#undef X
};

static void bad(void) { fprintf(stderr, "oxy: invalid or damaged bytecode file\n"); exit(1); }

static void put(FILE *f, const void *p, size_t n) { if (n && fwrite(p, 1, n, f) != n) { fprintf(stderr, "oxy: write failed\n"); exit(1); } }
static void put32(FILE *f, int32_t v) { put(f, &v, 4); }
static void putstr(FILE *f, const char *s) { put32(f, (int32_t)strlen(s)); put(f, s, strlen(s)); }
static void get(FILE *f, void *p, size_t n) { if (n && fread(p, 1, n, f) != n) bad(); }
static int32_t get32(FILE *f) { int32_t v; get(f, &v, 4); return v; }
static int count(FILE *f, int max) { int32_t v = get32(f); if (v < 0 || v > max) bad(); return v; }
static char *getstr(FILE *f) { int n = count(f, 1 << 24); char *s = xalloc((size_t)n + 1); get(f, s, n); return s; }

/* integers are stored in the host byte order (little-endian on x86 and ARM) */
void module_write(const Module *m, const char *path) {
    FILE *f = fopen(path, "wb");
    if (!f) { fprintf(stderr, "oxy: cannot write %s\n", path); exit(1); }
    put(f, MAGIC, 8);
    put32(f, m->nstrs); for (int i = 0; i < m->nstrs; i++) putstr(f, m->strs[i]);
    put32(f, m->nconsts); put(f, m->consts, (size_t)m->nconsts * 8);
    put32(f, m->nfuncs); put32(f, m->main);
    for (int i = 0; i < m->nfuncs; i++) {
        Func *x = &m->funcs[i];
        putstr(f, x->name); put32(f, x->nslots); put32(f, x->nparams); put32(f, x->nret); put32(f, x->ncode);
        put(f, x->code, (size_t)x->ncode * sizeof(Ins));
    }
    put32(f, m->npars);
    for (int i = 0; i < m->npars; i++) {
        Par *p = &m->pars[i];
        put32(f, p->var); put32(f, p->end); put32(f, p->nsums);
        for (int k = 0; k < p->nsums; k++) { put32(f, p->slot[k]); put32(f, p->is_float[k]); }
    }
    if (fclose(f)) { fprintf(stderr, "oxy: write failed\n"); exit(1); }
}

Module module_read(const char *path) {
    Module m = {0}; char magic[8];
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "oxy: cannot open %s\n", path); exit(1); }
    get(f, magic, 8); if (memcmp(magic, MAGIC, 8)) bad();
    m.nstrs = count(f, 1 << 20); m.strs = xalloc(((size_t)m.nstrs + 1) * sizeof(char *));
    for (int i = 0; i < m.nstrs; i++) m.strs[i] = getstr(f);
    m.nconsts = count(f, 1 << 22); m.consts = xalloc(((size_t)m.nconsts + 1) * 8); get(f, m.consts, (size_t)m.nconsts * 8);
    m.nfuncs = count(f, 1 << 16); m.main = get32(f); m.funcs = xalloc(((size_t)m.nfuncs + 1) * sizeof(Func));
    for (int i = 0; i < m.nfuncs; i++) {
        Func *x = &m.funcs[i];
        x->name = getstr(f); x->nslots = get32(f); x->nparams = get32(f); x->nret = get32(f); x->ncode = count(f, 1 << 22);
        x->code = xalloc(((size_t)x->ncode + 1) * sizeof(Ins)); get(f, x->code, (size_t)x->ncode * sizeof(Ins));
    }
    m.npars = count(f, 1 << 16); m.pars = xalloc(((size_t)m.npars + 1) * sizeof(Par));
    for (int i = 0; i < m.npars; i++) {
        Par *p = &m.pars[i];
        p->var = get32(f); p->end = get32(f); p->nsums = count(f, 1 << 16);
        p->slot = xalloc(((size_t)p->nsums + 1) * sizeof(int)); p->is_float = xalloc(((size_t)p->nsums + 1) * sizeof(int));
        for (int k = 0; k < p->nsums; k++) { p->slot[k] = get32(f); p->is_float[k] = get32(f); }
    }
    fclose(f);
    module_verify(&m);
    return m;
}

/* Reject bytecode that could touch memory outside its frame. Indirect addresses are checked at run time. */
void module_verify(const Module *m) {
    if (m->main < 0 || m->main >= m->nfuncs || m->funcs[m->main].nparams || m->funcs[m->main].nret) bad();
    for (int i = 0; i < m->nfuncs; i++) {
        const Func *f = &m->funcs[i];
        int64_t n = f->nslots;
        if (n < 1 || n > 4000000 || f->nparams < 0 || f->nparams > n || f->nret < 0 || f->nret > n || !f->ncode) bad();
        int last = f->code[f->ncode - 1].op;
        if (last != OP_RET && last != OP_UNREACH && last != OP_JMP) bad();
#define SPAN(at, len) if ((at) < 0 || (int64_t)(len) < 1 || (int64_t)(at) + (int64_t)(len) > n) bad()
        for (int k = 0; k < f->ncode; k++) {
            const Ins *x = &f->code[k];
            if (x->op < 0 || x->op >= OP_COUNT) bad();
            const int32_t v[4] = {x->a, x->b, x->c, x->d};
            for (int j = 0; j < 4; j++) {
                if (kinds[x->op][j] == 's' && (v[j] < 0 || v[j] >= n)) bad();
                if (kinds[x->op][j] == 'j' && (v[j] < 0 || v[j] >= f->ncode)) bad();
            }
            switch (x->op) {
            case OP_CONST: if (x->b < 0 || x->b >= m->nconsts) bad(); break;
            case OP_COPY: SPAN(x->a, x->c); SPAN(x->b, x->c); break;
            case OP_LDX: SPAN(x->b, x->d); break;
            case OP_STX: SPAN(x->a, x->d); break;
            case OP_CHK: if (x->b < 1) bad(); break;
            case OP_ELEM: if (x->d < 1) bad(); break;
            case OP_LOAD: if (x->c < 0) bad(); SPAN(x->a, x->d); break;
            case OP_STORE: if (x->b < 0) bad(); SPAN(x->c, x->d); break;
            case OP_FILL: if (x->c < 1 || x->c > n || x->d < 1) bad(); SPAN(x->a, (int64_t)x->c * x->d); SPAN(x->b, x->d); break;
            case OP_CALL: {
                if (x->a < 0 || x->a >= m->nfuncs) bad();
                const Func *g = &m->funcs[x->a];
                if (g->nparams) SPAN(x->b, g->nparams);
                if (g->nret) SPAN(x->c, g->nret);
                break;
            }
            case OP_RET: if (x->b != f->nret) bad(); if (x->b) SPAN(x->a, x->b); break;
            case OP_PRINT: if (x->b < 0 || x->b > PRINT_STR) bad(); break;
            case OP_PAR: {
                if (x->c < 0 || x->c >= m->npars) bad();
                const Par *p = &m->pars[x->c];
                if (p->var < 0 || p->var >= n || p->end <= k || p->end >= f->ncode) bad();
                for (int j = 0; j < p->nsums; j++) if (p->slot[j] < 0 || p->slot[j] >= n) bad();
                break;
            }
            default: break;
            }
        }
#undef SPAN
    }
}

void module_dump(const Module *m) {
    for (int i = 0; i < m->nfuncs; i++) {
        const Func *f = &m->funcs[i];
        printf("fn %s  (slots %d, params %d, returns %d)\n", f->name, f->nslots, f->nparams, f->nret);
        for (int k = 0; k < f->ncode; k++) {
            const Ins *x = &f->code[k];
            printf("  %4d  %-8s %d %d %d %d    ; line %d\n", k, names[x->op], x->a, x->b, x->c, x->d, x->line);
        }
    }
}
