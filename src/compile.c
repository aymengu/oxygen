/* Type checker and register-bytecode generator.
   Every value is a run of 8-byte slots in the function's frame. */
#include "oxy.h"

#define MAX_SLOTS 125000          /* 1 MB per value, as in the C backend */
#define MAX_FRAME (4 * 1000 * 1000)

typedef enum { TY_INT, TY_FLOAT, TY_BOOL, TY_STR, TY_ARR, TY_STRUCT } TyKind;
typedef struct Type Type;
struct Type {
    TyKind k; const char *name; int size;
    Type *elem; int count;                              /* array */
    int nf; const char **fname; Type **ftype; int *foff; /* struct */
    int state; Type *next;
};
static Type t_int = {.k = TY_INT, .name = "int", .size = 1}, t_float = {.k = TY_FLOAT, .name = "float", .size = 1},
            t_bool = {.k = TY_BOOL, .name = "bool", .size = 1}, t_str = {.k = TY_STR, .name = "str", .size = 1};

/* A value lives either at frame slot `slot`, or at memory[frame[slot] + off]. */
typedef struct { Type *t; bool indirect; int slot, off; int def; /* instruction that may be retargeted, or -1 */ } Val;
typedef struct { const char *name; Type *t; bool mut, ref; int slot; } Sym;
typedef struct { int *v; int n, cap; } Jumps;
typedef struct Loop { Jumps brk, cont; struct Loop *up; } Loop;

static Program *prog; static Module mod;
static Type **structs, *arrays;
static Type **rets, ***params;
static Func *fn; static Type *fret;
static Sym *syms; static int nsyms, csyms;
static int top;
static Loop *loop;
static int par_scope = -1;          /* number of symbols outside the parallel loop, or -1 */
static List *par_sums;

static const char *tname(Type *t) {
    if (!t) return "nothing";
    if (t->k != TY_ARR) return t->name;
    const char *e = tname(t->elem);
    char *s = xalloc(strlen(e) + 32);
    sprintf(s, "[%s; %d]", e, t->count);
    return s;
}

static int find_struct(const char *n) { for (int i = 0; i < prog->ns; i++) if (!strcmp(prog->s[i].name, n)) return i; return -1; }
static int find_fn(const char *n) { for (int i = 0; i < prog->nf; i++) if (!strcmp(prog->f[i].name, n)) return i; return -1; }

static Type *resolve(TypeRef *r, int line);
static Type *struct_type(int i) {
    Type *t = structs[i];
    StructDecl *d = &prog->s[i];
    if (t->state == 2) return t;
    if (t->state == 1) fail(d->line, "type %s contains itself", d->name);
    t->state = 1;
    t->nf = d->n; t->fname = xalloc(d->n * sizeof *t->fname); t->ftype = xalloc(d->n * sizeof *t->ftype); t->foff = xalloc(d->n * sizeof *t->foff);
    int64_t size = 0;
    for (int f = 0; f < d->n; f++) {
        t->fname[f] = d->f[f].name; t->ftype[f] = resolve(d->f[f].type, d->line); t->foff[f] = (int)size;
        size += t->ftype[f]->size;
        if (size > MAX_SLOTS) fail(d->line, "%s is too big for the stack (limit 1 MB in v0.2)", d->name);
    }
    t->size = (int)size; t->state = 2;
    return t;
}

static Type *array_of(Type *e, int64_t count, int line) {
    if (count < 1) fail(line, "array size must be at least 1");
    if (count > MAX_SLOTS / e->size) fail(line, "[%s; %" PRId64 "] is too big for the stack (limit 1 MB in v0.2)", tname(e), count);
    for (Type *t = arrays; t; t = t->next) if (t->elem == e && t->count == count) return t;
    Type *t = xalloc(sizeof *t);
    t->k = TY_ARR; t->elem = e; t->count = (int)count; t->size = (int)(e->size * count); t->next = arrays; arrays = t;
    return t;
}

static Type *resolve(TypeRef *r, int line) {
    if (!r) return NULL;
    if (r->elem) return array_of(resolve(r->elem, line), r->count, line);
    if (!strcmp(r->name, "int")) return &t_int;
    if (!strcmp(r->name, "float")) return &t_float;
    if (!strcmp(r->name, "bool")) return &t_bool;
    if (!strcmp(r->name, "str")) return &t_str;
    int i = find_struct(r->name);
    if (i < 0) fail(line, "unknown type '%s'", r->name);
    return struct_type(i);
}

/* ---- emitting ---- */
static int emit(int line, Op op, int a, int b, int c, int d) {
    fn->code = grow(fn->code, fn->ncode, &fn->cap, sizeof(Ins));
    fn->code[fn->ncode] = (Ins){op, a, b, c, d, line};
    return fn->ncode++;
}
static int slots(int n, int line) {
    int s = top;
    if (n > MAX_FRAME - top) fail(line, "function uses too much stack");
    top += n;
    if (top > fn->nslots) fn->nslots = top;
    return s;
}
static int constant(int64_t v) {
    for (int i = 0; i < mod.nconsts; i++) if (mod.consts[i] == v) return i;
    mod.consts = grow(mod.consts, mod.nconsts, &mod.cconsts, sizeof v);
    mod.consts[mod.nconsts] = v;
    return mod.nconsts++;
}
static Val local(Type *t, int slot) { return (Val){t, false, slot, 0, -1}; }
static Val load_const(Type *t, int64_t v, int line) {
    int s = slots(1, line);
    Val r = local(t, s);
    r.def = emit(line, OP_CONST, s, constant(v), 0, 0);
    return r;
}
static Val result(Type *t, Op op, int a, int b, int line) {
    int s = slots(1, line);
    Val v = local(t, s);
    v.def = emit(line, op, s, a, b, 0);
    return v;
}
/* Copy a value into the given frame slot. */
static void move_to(int dst, Val v, int line) {
    if (!v.t) return;
    if (v.indirect) emit(line, OP_LOAD, dst, v.slot, v.off, v.t->size);
    else if (v.def >= 0 && v.def == fn->ncode - 1) fn->code[v.def].a = dst;
    else if (v.slot != dst) {
        if (v.t->size == 1) emit(line, OP_MOV, dst, v.slot, 0, 0);
        else emit(line, OP_COPY, dst, v.slot, v.t->size, 0);
    }
}
/* Make sure a value sits directly in the frame. */
static Val rvalue(Val v, int line) {
    if (!v.indirect || !v.t) return v;
    int s = slots(v.t->size, line);
    move_to(s, v, line);
    return local(v.t, s);
}
/* A slot holding the absolute address of a value. */
static int address(Val v, int line) {
    if (v.indirect && !v.off) return v.slot;
    int s = slots(1, line);
    if (v.indirect) emit(line, OP_ADDK, s, v.slot, v.off, 0);
    else emit(line, OP_LEA, s, v.slot, 0, 0);
    return s;
}

/* ---- expressions ---- */
static void want(Type *got, Type *exp, int line, const char *fmt, ...) {
    if (got == exp) return;
    char what[256]; va_list ap; va_start(ap, fmt); vsnprintf(what, sizeof what, fmt, ap); va_end(ap);
    fail(line, "%s: expected %s, got %s", what, tname(exp), tname(got));
}
static int lookup(const char *n, int line) {
    for (int i = nsyms - 1; i >= 0; i--) if (!strcmp(syms[i].name, n)) return i;
    fail(line, "unknown variable '%s'", n);
    return 0;
}
static bool is_sum(const char *n) {
    if (par_scope < 0) return false;
    for (int i = 0; i < par_sums->n; i++) if (!strcmp(par_sums->v[i]->name, n)) return true;
    return false;
}
static void declare(const char *n, Type *t, bool mut, int slot, bool ref, int line) {
    for (int i = 0; i < nsyms; i++) if (!strcmp(syms[i].name, n)) fail(line, "'%s' already exists (no shadowing)", n);
    syms = grow(syms, nsyms, &csyms, sizeof *syms);
    syms[nsyms++] = (Sym){n, t, mut, ref, slot};
}
static Val sym_val(Sym *s) { return s->ref ? (Val){s->t, true, s->slot, 0, -1} : local(s->t, s->slot); }

static Val expr(Node *e);

static Val field(Val v, const char *f, int line) {
    if (v.t && v.t->k == TY_STRUCT)
        for (int i = 0; i < v.t->nf; i++) if (!strcmp(v.t->fname[i], f)) {
            if (v.indirect) v.off += v.t->foff[i]; else v.slot += v.t->foff[i];
            v.t = v.t->ftype[i]; v.def = -1;
            return v;
        }
    fail(line, "%s has no field '%s'", tname(v.t), f);
    return v;
}

static Val element(Val base, Val idx, int line) {
    Type *a = base.t;
    int i = rvalue(idx, line).slot;
    int addr = address(base, line);
    emit(line, OP_CHK, i, a->count, 0, 0);
    int s = slots(1, line);
    emit(line, OP_ELEM, s, addr, i, a->elem->size);
    return (Val){a->elem, true, s, 0, -1};
}

static bool one_of(const char *s, const char *a, const char *b, const char *c, const char *d, const char *e, const char *f) {
    const char *l[] = {a, b, c, d, e, f};
    for (int i = 0; i < 6; i++) if (l[i] && !strcmp(s, l[i])) return true;
    return false;
}

static Val binary(const char *op, Node *ea, Node *eb, int line) {
    Val a = expr(ea);
    if (!strcmp(op, "and") || !strcmp(op, "or")) {
        want(a.t, &t_bool, line, "'%s'", op);
        int r = slots(1, line);
        move_to(r, a, line);
        int j = emit(line, *op == 'a' ? OP_JZ : OP_JNZ, r, 0, 0, 0);
        Val b = expr(eb); want(b.t, &t_bool, line, "'%s'", op);
        move_to(r, b, line);
        fn->code[j].b = fn->ncode;
        return local(&t_bool, r);
    }
    a = rvalue(a, line);
    Val b = expr(eb);
    if (a.t != b.t) fail(line, "'%s' needs matching types, got %s and %s", op, tname(a.t), tname(b.t));
    b = rvalue(b, line);
    bool fl = a.t == &t_float;
    bool eq = !strcmp(op, "==") || !strcmp(op, "!=");
    if (eq) {
        if (a.t != &t_int && a.t != &t_float && a.t != &t_bool) fail(line, "cannot compare %s", tname(a.t));
    } else if ((a.t != &t_int && a.t != &t_float) || (!strcmp(op, "%") && a.t != &t_int))
        fail(line, "'%s' does not work on %s", op, tname(a.t));
    static const char *ops[] = {"==", "!=", "<", "<=", ">", ">=", "+", "-", "*", "/", "%"};
    static const Op iop[] = {OP_EQ, OP_NE, OP_LT, OP_LE, OP_GT, OP_GE, OP_ADD, OP_SUB, OP_MUL, OP_DIV, OP_MOD};
    static const Op fop[] = {OP_FEQ, OP_FNE, OP_FLT, OP_FLE, OP_FGT, OP_FGE, OP_FADD, OP_FSUB, OP_FMUL, OP_FDIV, OP_MOD};
    int i = 0;
    while (strcmp(ops[i], op)) i++;
    return result(i < 6 ? &t_bool : a.t, fl ? fop[i] : iop[i], a.slot, b.slot, line);
}

static Val call(Node *e) {
    int line = e->line, n = e->list.n;
    const char *name = e->name;
    int si = find_struct(name), fi = si < 0 ? find_fn(name) : -1;
    Val *v = xalloc((n + 1) * sizeof *v);
    for (int i = 0; i < n; i++) v[i] = expr(e->list.v[i]);
    if (si >= 0 || fi >= 0) {
        int np = si >= 0 ? prog->s[si].n : prog->f[fi].n;
        if (n != np) fail(line, "'%s' takes %d values, got %d", name, np, n);
        for (int i = 0; i < n; i++) {
            if (si >= 0) want(v[i].t, structs[si]->ftype[i], line, "'%s' of '%s'", structs[si]->fname[i], name);
            else want(v[i].t, params[fi][i], line, "'%s' of '%s'", prog->f[fi].p[i].name, name);
        }
        if (si >= 0) {
            Type *t = structs[si];
            int s = slots(t->size, line);
            for (int i = 0; i < n; i++) move_to(s + t->foff[i], v[i], line);
            return local(t, s);
        }
        /* big arguments are passed by address: parameters are read-only */
        int args = slots(mod.funcs[fi].nparams, line), off = 0;
        for (int i = 0; i < n; i++) {
            if (v[i].t->size > 8) {
                int mark = top;
                emit(line, OP_MOV, args + off, address(v[i], line), 0, 0);
                top = mark; off++;
            } else { move_to(args + off, v[i], line); off += v[i].t->size; }
        }
        Type *ret = rets[fi];
        int dst = slots(ret ? ret->size : 0, line);
        emit(line, OP_CALL, fi, args, ret ? dst : 0, 0);
        return local(ret, dst);
    }
    Val none = local(NULL, 0);
    if (one_of(name, "write", "key", "sleep", "random", "clear", "home")) {
        if (par_scope >= 0) fail(line, "%s() is not allowed inside a parallel loop", name);
        int count = one_of(name, "key", "clear", "home", 0, 0, 0) ? 0 : 1;
        if (strcmp(name, "write") && n != count) fail(line, "'%s' takes %d values", name, count);
        if (one_of(name, "sleep", "random", 0, 0, 0, 0)) { want(v[0].t, &t_int, line, "%s()", name); v[0] = rvalue(v[0], line); }
        if (!strcmp(name, "key")) { int s = slots(1, line); emit(line, OP_KEY, s, 0, 0, 0); return local(&t_int, s); }
        if (!strcmp(name, "random")) return result(&t_int, OP_RANDOM, v[0].slot, 0, line);
        if (!strcmp(name, "sleep")) emit(line, OP_SLEEP, v[0].slot, 0, 0, 0);
        if (!strcmp(name, "clear")) emit(line, OP_CLEAR, 0, 0, 0, 0);
        if (!strcmp(name, "home")) emit(line, OP_HOME, 0, 0, 0, 0);
        if (strcmp(name, "write")) return none;
    }
    if (!strcmp(name, "write") || !strcmp(name, "print")) {
        bool pr = *name == 'p';
        if (pr && par_scope >= 0) fail(line, "print is not allowed inside a parallel loop");
        for (int i = 0; i < n; i++) v[i] = rvalue(v[i], line);
        for (int i = 0; i < n; i++) {
            if (pr && i) emit(line, OP_SPACE, 0, 0, 0, 0);
            Type *t = v[i].t;
            int k = t == &t_int ? PRINT_INT : t == &t_float ? PRINT_FLOAT : t == &t_bool ? PRINT_BOOL : t == &t_str ? PRINT_STR : -1;
            if (k < 0) fail(line, "cannot %s %s", name, tname(t));
            emit(line, OP_PRINT, v[i].slot, k, 0, 0);
        }
        if (pr) emit(line, OP_NL, 0, 0, 0, 0);
        return none;
    }
    if (!one_of(name, "len", "int", "float", "sqrt", 0, 0)) fail(line, "unknown function '%s'", name);
    if (n != 1) fail(line, "'%s' takes 1 value", name);
    if (!strcmp(name, "len")) {
        if (!v[0].t || v[0].t->k != TY_ARR) fail(line, "len() needs an array");
        return load_const(&t_int, v[0].t->count, line);
    }
    bool to_float = !strcmp(name, "float");
    want(v[0].t, to_float ? &t_int : &t_float, line, "%s()", name);
    Val x = rvalue(v[0], line);
    if (to_float) return result(&t_float, OP_ITOF, x.slot, 0, line);
    if (!strcmp(name, "int")) return result(&t_int, OP_FTOI, x.slot, 0, line);
    return result(&t_float, OP_SQRT, x.slot, 0, line);
}

static Val expr(Node *e) {
    int line = e->line;
    switch (e->kind) {
    case E_INT: return load_const(&t_int, e->ival, line);
    case E_BOOL: return load_const(&t_bool, e->ival, line);
    case E_FLOAT: { int64_t bits; memcpy(&bits, &e->fval, 8); return load_const(&t_float, bits, line); }
    case E_STR: {
        int i = 0;
        while (i < mod.nstrs && strcmp(mod.strs[i], e->name)) i++;
        if (i == mod.nstrs) { mod.strs = grow(mod.strs, mod.nstrs, &mod.cstrs, sizeof(char *)); mod.strs[mod.nstrs++] = (char *)e->name; }
        return load_const(&t_str, i, line);
    }
    case E_VAR: {
        int i = lookup(e->name, line);
        if (is_sum(e->name)) fail(line, "'%s' can only be added to (+=) inside this parallel loop", e->name);
        return sym_val(&syms[i]);
    }
    case E_NOT: {
        Val v = expr(e->a); want(v.t, &t_bool, line, "'not'");
        v = rvalue(v, line);
        return result(&t_bool, OP_NOT, v.slot, 0, line);
    }
    case E_NEG: {
        Val v = expr(e->a);
        if (v.t == &t_float) { v = rvalue(v, line); return result(&t_float, OP_FNEG, v.slot, 0, line); }
        want(v.t, &t_int, line, "'-'");
        v = rvalue(v, line);
        Val zero = load_const(&t_int, 0, line);
        return result(&t_int, OP_SUB, zero.slot, v.slot, line);
    }
    case E_BIN: return binary(e->op, e->a, e->b, line);
    case E_ARRAY: {
        int n = e->list.n;
        Val *v = xalloc(n * sizeof *v);
        for (int i = 0; i < n; i++) v[i] = expr(e->list.v[i]);
        for (int i = 0; i < n; i++) want(v[i].t, v[0].t, line, "array item");
        if (!v[0].t) fail(line, "array item has no value");
        Type *t = array_of(v[0].t, n, line);
        int s = slots(t->size, line);
        for (int i = 0; i < n; i++) move_to(s + i * t->elem->size, v[i], line);
        return local(t, s);
    }
    case E_REPEAT: {
        Val v = expr(e->a);
        if (!v.t) fail(line, "array item has no value");
        v = rvalue(v, line);
        Type *t = array_of(v.t, e->ival, line);
        int s = slots(t->size, line);
        emit(line, OP_FILL, s, v.slot, t->count, t->elem->size);
        return local(t, s);
    }
    case E_INDEX: {
        Val a = expr(e->a);
        if (!a.t || a.t->k != TY_ARR) fail(line, "cannot index %s", tname(a.t));
        Val i = expr(e->b); want(i.t, &t_int, line, "index");
        if (!a.indirect && a.t->elem->size == 1) {       /* fast path: scalar in a local array */
            i = rvalue(i, line);
            int s = slots(1, line);
            Val v = local(a.t->elem, s);
            v.def = emit(line, OP_LDX, s, a.slot, i.slot, a.t->count);
            return v;
        }
        return element(a, i, line);
    }
    case E_FIELD: return field(expr(e->a), e->name, line);
    case E_CALL: return call(e);
    default: fail(line, "not an expression"); return local(NULL, 0);
    }
}

static Val lvalue(Node *e) {
    int line = e->line;
    if (e->kind == E_VAR) {
        int i = lookup(e->name, line);
        if (i < par_scope) fail(line, "parallel loop cannot change outer variable '%s' (only 'sum' variables, with +=)", e->name);
        if (!syms[i].mut) fail(line, "'%s' cannot change (declare it with 'var')", e->name);
        return sym_val(&syms[i]);
    }
    if (e->kind == E_FIELD) return field(lvalue(e->a), e->name, line);
    if (e->kind == E_INDEX) {
        Val a = lvalue(e->a);
        if (!a.t || a.t->k != TY_ARR) fail(line, "cannot index %s", tname(a.t));
        Val i = expr(e->b); want(i.t, &t_int, line, "index");
        return element(a, i, line);
    }
    fail(line, "cannot assign to this");
    return local(NULL, 0);
}

/* ---- statements ---- */
static void stmt(Node *st);
static void block(List *body) {
    int ns = nsyms, mark = top;
    for (int i = 0; i < body->n; i++) stmt(body->v[i]);
    nsyms = ns; top = mark;
}
static void jump_here(Jumps *j, int target) { for (int i = 0; i < j->n; i++) fn->code[j->v[i]].a = target; }
static void add_jump(Jumps *j, int at) { j->v = grow(j->v, j->n, &j->cap, sizeof(int)); j->v[j->n++] = at; }

/* evaluate `a..b` into two slots that live as long as the loop */
static void range_slots(Node *st, int *lo, int *hi) {
    *lo = slots(1, st->line); *hi = slots(1, st->line);
    Val a = expr(st->a); want(a.t, &t_int, st->line, "range start"); move_to(*lo, a, st->line);
    Val b = expr(st->b); want(b.t, &t_int, st->line, "range end"); move_to(*hi, b, st->line);
}

static void assign(Node *st) {
    int line = st->line;
    Node *target = st->a;
    if (target->kind == E_VAR && is_sum(target->name)) {
        if (!st->op || strcmp(st->op, "+")) fail(line, "use += with sum variable '%s'", target->name);
        Val c = expr(st->b);
        Sym *s = &syms[lookup(target->name, line)];
        want(c.t, s->t, line, "sum");
        c = rvalue(c, line);
        emit(line, s->t == &t_int ? OP_ADD : OP_FADD, s->slot, s->slot, c.slot, 0);
        return;
    }
    Val v = rvalue(st->op ? binary(st->op, target, st->b, line) : expr(st->b), line);
    if (target->kind == E_INDEX) {                   /* fast path: scalar in a local array */
        Val a = lvalue(target->a);
        if (!a.t || a.t->k != TY_ARR) fail(line, "cannot index %s", tname(a.t));
        Val i = expr(target->b); want(i.t, &t_int, line, "index");
        if (!a.indirect && a.t->elem->size == 1) {
            want(v.t, a.t->elem, line, "assignment");
            i = rvalue(i, line);
            emit(line, OP_STX, a.slot, i.slot, v.slot, a.t->count);
        } else {
            Val l = element(a, i, line);
            want(v.t, l.t, line, "assignment");
            emit(line, OP_STORE, l.slot, l.off, v.slot, v.t->size);
        }
        return;
    }
    Val l = lvalue(target);
    want(v.t, l.t, line, "assignment");
    if (l.indirect) emit(line, OP_STORE, l.slot, l.off, v.slot, v.t->size);
    else move_to(l.slot, v, line);
}

static bool returns(List *body) {
    for (int i = 0; i < body->n; i++) {
        Node *s = body->v[i];
        if (s->kind == S_RETURN || (s->kind == S_IF && returns(&s->list) && returns(&s->other))) return true;
    }
    return false;
}

static void stmt(Node *st) {
    int line = st->line, mark = top;
    switch (st->kind) {
    case S_LET: {
        Type *decl = resolve(st->type, line);
        Val v = expr(st->a);
        if (!v.t) fail(line, "nothing to store: that function returns no value");
        if (decl) want(v.t, decl, line, "'%s'", st->name);
        top = mark;                        /* the variable may reuse the temporaries' space */
        int s = slots(v.t->size, line);    /* copies only ever move downwards */
        move_to(s, v, line);
        declare(st->name, v.t, st->mut, s, false, line);
        return;                            /* keep the slot until the block ends */
    }
    case S_ASSIGN: assign(st); break;
    case S_EXPR: expr(st->a); break;
    case S_IF: {
        Val c = expr(st->a); want(c.t, &t_bool, line, "'if' condition");
        c = rvalue(c, line);
        int j = emit(line, OP_JZ, c.slot, 0, 0, 0);
        top = mark;
        block(&st->list);
        if (st->other.n) {
            int over = emit(line, OP_JMP, 0, 0, 0, 0);
            fn->code[j].b = fn->ncode;
            block(&st->other);
            fn->code[over].a = fn->ncode;
        } else fn->code[j].b = fn->ncode;
        break;
    }
    case S_WHILE: {
        int start = fn->ncode;
        Val c = expr(st->a); want(c.t, &t_bool, line, "'while' condition");
        c = rvalue(c, line);
        int out = emit(line, OP_JZ, c.slot, 0, 0, 0);
        top = mark;
        Loop l = {{0}, {0}, loop}; loop = &l;
        block(&st->list);
        loop = l.up;
        emit(line, OP_JMP, start, 0, 0, 0);
        fn->code[out].b = fn->ncode;
        jump_here(&l.brk, fn->ncode); jump_here(&l.cont, start);
        break;
    }
    case S_FOR: {
        int lo, hi; range_slots(st, &lo, &hi);
        int ns = nsyms;
        declare(st->name, &t_int, false, lo, false, line);
        int start = fn->ncode, cond = slots(1, line);
        emit(line, OP_LT, cond, lo, hi, 0);
        int out = emit(line, OP_JZ, cond, 0, 0, 0);
        Loop l = {{0}, {0}, loop}; loop = &l;
        block(&st->list);
        loop = l.up;
        int step = emit(line, OP_INC, lo, 0, 0, 0);
        emit(line, OP_JMP, start, 0, 0, 0);
        fn->code[out].b = fn->ncode;
        jump_here(&l.brk, fn->ncode); jump_here(&l.cont, step);
        nsyms = ns;
        break;
    }
    case S_PARALLEL: {
        if (par_scope >= 0) fail(line, "parallel loops cannot be nested");
        int lo, hi; range_slots(st, &lo, &hi);
        Par p = {0};
        p.nsums = st->other.n;
        p.slot = xalloc((p.nsums + 1) * sizeof(int)); p.is_float = xalloc((p.nsums + 1) * sizeof(int));
        for (int i = 0; i < p.nsums; i++) {
            const char *v = st->other.v[i]->name;
            Sym *s = &syms[lookup(v, line)];
            if (!s->mut || (s->t != &t_int && s->t != &t_float)) fail(line, "sum '%s' must be an int or float 'var'", v);
            for (int k = 0; k < i; k++) if (p.slot[k] == s->slot) fail(line, "sum '%s' is listed twice", v);
            p.slot[i] = s->slot; p.is_float[i] = s->t == &t_float;
        }
        int id = mod.npars;
        mod.pars = grow(mod.pars, mod.npars, &mod.cpars, sizeof p); mod.npars++;
        Loop *outer = loop; loop = NULL;
        par_scope = nsyms; par_sums = &st->other;
        p.var = slots(1, line);
        declare(st->name, &t_int, false, p.var, false, line);
        emit(line, OP_PAR, lo, hi, id, 0);
        Loop l = {{0}, {0}, NULL}; loop = &l;
        block(&st->list);
        int end = emit(line, OP_PAREND, 0, 0, 0, 0);
        jump_here(&l.cont, end);
        p.end = fn->ncode; mod.pars[id] = p;
        nsyms = par_scope; par_scope = -1; loop = outer;
        break;
    }
    case S_BREAK: case S_CONTINUE: {
        bool brk = st->kind == S_BREAK;
        if (brk && par_scope >= 0 && loop && !loop->up) fail(line, "cannot break out of a parallel loop");
        if (!loop) fail(line, "'%s' outside a loop", brk ? "break" : "continue");
        add_jump(brk ? &loop->brk : &loop->cont, emit(line, OP_JMP, 0, 0, 0, 0));
        break;
    }
    case S_RETURN:
        if (par_scope >= 0) fail(line, "cannot return from inside a parallel loop");
        if (!st->a) { want(NULL, fret, line, "return"); emit(line, OP_RET, 0, 0, 0, 0); }
        else {
            Val v = expr(st->a); want(v.t, fret, line, "return");
            v = rvalue(v, line);
            emit(line, OP_RET, v.slot, v.t ? v.t->size : 0, 0, 0);
        }
        break;
    default: fail(line, "not a statement");
    }
    top = mark;
}

Module compile(Program *p) {
    prog = p;
    structs = xalloc((p->ns + 1) * sizeof *structs);
    for (int i = 0; i < p->ns; i++) { structs[i] = xalloc(sizeof(Type)); structs[i]->k = TY_STRUCT; structs[i]->name = p->s[i].name; }
    for (int i = 0; i < p->ns; i++) {
        const char *n = p->s[i].name;
        if (one_of(n, "int", "float", "bool", "str", 0, 0) || one_of(n, "print", "len", "int", "float", "sqrt", "write")
            || one_of(n, "key", "sleep", "random", "clear", "home", 0) || find_fn(n) >= 0)
            fail(p->s[i].line, "'%s' is already taken", n);
        struct_type(i);
    }
    mod.nfuncs = p->nf; mod.funcs = xalloc((p->nf + 1) * sizeof(Func));
    rets = xalloc((p->nf + 1) * sizeof *rets); params = xalloc((p->nf + 1) * sizeof *params);
    for (int i = 0; i < p->nf; i++) {       /* all signatures first, so calls can go forward */
        FnDecl *d = &p->f[i];
        if (one_of(d->name, "print", "len", "int", "float", "sqrt", "write") || one_of(d->name, "key", "sleep", "random", "clear", "home", 0))
            fail(d->line, "'%s' is a built-in", d->name);
        mod.funcs[i].name = (char *)d->name;
        params[i] = xalloc((d->n + 1) * sizeof(Type *));
        for (int k = 0; k < d->n; k++) {
            params[i][k] = resolve(d->p[k].type, d->line);
            mod.funcs[i].nparams += params[i][k]->size > 8 ? 1 : params[i][k]->size;
        }
        rets[i] = resolve(d->ret, d->line);
        mod.funcs[i].nret = rets[i] ? rets[i]->size : 0;
    }
    mod.main = find_fn("main");
    if (mod.main < 0) fail(1, "missing fn main()");
    if (p->f[mod.main].n || p->f[mod.main].ret) fail(p->f[mod.main].line, "main takes nothing and returns nothing");
    for (int i = 0; i < p->nf; i++) {
        FnDecl *d = &p->f[i];
        fn = &mod.funcs[i]; fret = rets[i]; nsyms = 0; top = 0; loop = NULL;
        for (int k = 0; k < d->n; k++) {
            bool ref = params[i][k]->size > 8;
            declare(d->p[k].name, params[i][k], false, slots(ref ? 1 : params[i][k]->size, d->line), ref, d->line);
        }
        block(&d->body);
        if (fret) {
            if (!returns(&d->body)) fail(d->line, "'%s' does not return a value on every path", d->name);
            emit(d->line, OP_UNREACH, 0, 0, 0, 0);
        } else emit(d->line, OP_RET, 0, 0, 0, 0);
        if (!fn->nslots) fn->nslots = 1;
    }
    return mod;
}
