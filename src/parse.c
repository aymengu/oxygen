/* Lexer and recursive-descent parser. */
#include "oxy.h"
#include <ctype.h>

typedef enum { T_NL, T_EOF, T_INT, T_FLOAT, T_STR, T_NAME, T_KW, T_OP } Tk;
typedef struct { Tk k; const char *v; int line; } Tok;
static Tok *toks; static int ntoks, ctoks, pos;

static bool in(const char *v, const char *set) {   /* set is space separated */
    size_t n = strlen(v);
    for (const char *p = set; (p = strstr(p, v)); p += n)
        if ((p == set || p[-1] == ' ') && (p[n] == ' ' || !p[n])) return true;
    return false;
}
#define KEYWORDS "fn let var if else while for in return struct break continue and or not true false parallel"
#define CONTINUES "+ - * / % = == != < > <= >= += -= *= /= , and or not ( [ { . ->"

static void push(Tk k, const char *v, int line) {
    toks = grow(toks, ntoks, &ctoks, sizeof *toks);
    toks[ntoks++] = (Tok){k, v, line};
}
static char *slice(const char *s, size_t n) { char *r = xalloc(n + 1); memcpy(r, s, n); return r; }

static void lex(const char *s) {
    int line = 1, depth = 0, cap = 0; char *stack = NULL;
    while (*s) {
        unsigned char c = *s;
        const char *b = s;
        if (c == ' ' || c == '\t' || c == '\r') { s++; continue; }
        if (c == '/' && s[1] == '/') { while (*s && *s != '\n') s++; continue; }
        if (c == '\n') {
            s++; line++;
            if ((!depth || stack[depth-1] == '{') && ntoks && toks[ntoks-1].k != T_NL && !in(toks[ntoks-1].v, CONTINUES))
                push(T_NL, "\n", line - 1);
            continue;
        }
        if (isdigit(c)) {
            Tk k = T_INT;
            while (isdigit((unsigned char)*s) || *s == '_') s++;
            if (*s == '.' && isdigit((unsigned char)s[1])) { k = T_FLOAT; s++; while (isdigit((unsigned char)*s) || *s == '_') s++; }
            char *t = xalloc(s - b + 1); int n = 0;
            for (const char *p = b; p < s; p++) if (*p != '_') t[n++] = *p;
            push(k, t, line);
        } else if (isalpha(c) || c == '_') {
            while (isalnum((unsigned char)*s) || *s == '_') s++;
            char *t = slice(b, s - b);
            push(in(t, KEYWORDS) ? T_KW : T_NAME, t, line);
        } else if (c == '"') {
            char *t = xalloc(strlen(s) + 1); int n = 0;
            for (s++; *s != '"'; s++) {
                if (!*s || *s == '\n') fail(line, "unterminated string");
                if (*s == '\\') {
                    s++;
                    if (*s == 'n') t[n++] = '\n'; else if (*s == 't') t[n++] = '\t';
                    else if (*s == '"' || *s == '\\') t[n++] = *s; else fail(line, "unknown escape in string");
                } else t[n++] = *s;
            }
            s++;
            push(T_STR, t, line);
        } else {
            static const char *two[] = {"->", "..", "==", "!=", "<=", ">=", "+=", "-=", "*=", "/="};
            const char *v = NULL;
            for (int i = 0; i < 10; i++) if (!strncmp(s, two[i], 2)) { v = two[i]; break; }
            if (!v) { if (!strchr("-+*/%<>=(){}[],:;.", c)) fail(line, "unexpected character '%c'", c); v = slice(s, 1); }
            s += strlen(v);
            if (strchr("([{", v[0])) { stack = grow(stack, depth, &cap, 1); stack[depth++] = v[0]; }
            if (strchr(")]}", v[0]) && depth) depth--;
            push(*v == ';' ? T_NL : T_OP, v, line);
        }
    }
    push(T_NL, "\n", line); push(T_EOF, "", line);
}

#define PEEK (toks[pos].v)
#define KIND (toks[pos].k)
#define LINE (toks[pos].line)
static const char *next(void) { return toks[pos++].v; }
static bool is(const char *v) { return KIND != T_STR && !strcmp(PEEK, v); }
static bool eat(const char *v) { if (is(v)) { pos++; return true; } return false; }
static const char *shown(void) { return KIND == T_NL && PEEK[0] == '\n' ? "end of line" : PEEK; }
static void need(const char *v) { if (!eat(v)) fail(LINE, "expected '%s', found '%s'", v, shown()); }
static const char *name(void) { if (KIND != T_NAME) fail(LINE, "expected a name, found '%s'", shown()); return next(); }
static void skip(void) { while (KIND == T_NL) pos++; }

static Node *node(Kind k, int line) { Node *n = xalloc(sizeof *n); n->kind = k; n->line = line; return n; }
static void add(List *l, Node *n) { l->v = grow(l->v, l->n, &l->cap, sizeof *l->v); l->v[l->n++] = n; }
static int64_t number(const char *s, int line) {
    uint64_t v = 0;
    for (; *s; s++) {
        if (v > (uint64_t)(INT64_MAX - (*s - '0')) / 10) fail(line, "integer is too large");
        v = v * 10 + (*s - '0');
    }
    return (int64_t)v;
}

static int nesting;
static void enter(void) { if (++nesting > 2000) fail(LINE, "code is nested too deeply"); }

static TypeRef *type(void) {
    TypeRef *t = xalloc(sizeof *t);
    enter();
    if (eat("[")) {
        t->elem = type();
        if (!eat(";") && !is("\n")) fail(LINE, "array type is [type; size]");
        if (KIND != T_INT) fail(LINE, "array size must be a number");
        t->count = number(PEEK, LINE); pos++; need("]");
    } else t->name = name();
    nesting--;
    return t;
}

static Node *expr(int minp);
static List block(void);

static int prec(void) {
    if (KIND != T_OP && KIND != T_KW) return 0;
    if (is("or")) return 1;
    if (is("and")) return 2;
    if (in(PEEK, "== != < > <= >=")) return 4;
    if (in(PEEK, "+ -")) return 5;
    if (in(PEEK, "* / %")) return 6;
    return 0;
}

static Node *postfix(void) {
    int line = LINE; Node *e;
    if (KIND == T_INT) { e = node(E_INT, line); e->ival = number(next(), line); }
    else if (KIND == T_FLOAT) { e = node(E_FLOAT, line); e->fval = strtod(next(), NULL); }
    else if (KIND == T_STR) { e = node(E_STR, line); e->name = next(); }
    else if (is("true") || is("false")) { e = node(E_BOOL, line); e->ival = *next() == 't'; }
    else if (eat("(")) { e = expr(1); need(")"); }
    else if (eat("[")) {
        Node *first = expr(1);
        if (eat("\n") || eat(";")) {
            if (KIND != T_INT) fail(line, "repeat count must be a number");
            e = node(E_REPEAT, line); e->a = first; e->ival = number(next(), line);
        } else {
            e = node(E_ARRAY, line); add(&e->list, first);
            while (eat(",")) { if (is("]")) break; add(&e->list, expr(1)); }
        }
        need("]");
    } else {
        const char *n = name();
        if (eat("(")) {
            e = node(E_CALL, line); e->name = n;
            while (!eat(")")) { add(&e->list, expr(1)); if (!is(")")) need(","); }
        } else { e = node(E_VAR, line); e->name = n; }
    }
    for (;;) {
        if (is("[")) { Node *x = node(E_INDEX, LINE); pos++; x->a = e; x->b = expr(1); need("]"); e = x; }
        else if (is(".")) { Node *x = node(E_FIELD, LINE); pos++; x->a = e; x->name = name(); e = x; }
        else return e;
    }
}

static Node *expr(int minp) {
    int line = LINE, chain = 0; Node *left;
    enter();
    if (eat("not")) { left = node(E_NOT, line); left->a = expr(3); }
    else if (eat("-")) { left = node(E_NEG, line); left->a = expr(7); }
    else left = postfix();
    while (prec() && prec() >= minp) {
        int p = prec();
        Node *x = node(E_BIN, LINE); x->op = next(); x->a = left; x->b = expr(p + 1); left = x;
        enter(); chain++;   /* long chains make deep trees too */
    }
    nesting -= chain + 1;
    return left;
}

static Node *stmt(void);
static Node *if_(int line) {
    Node *n = node(S_IF, line);
    enter();
    n->a = expr(1); n->list = block();
    int save = pos; skip();
    if (eat("else")) {
        int l = LINE;
        if (eat("if")) add(&n->other, if_(l)); else n->other = block();
    } else pos = save;
    nesting--;
    return n;
}

static void range(Node *n) { n->name = name(); need("in"); n->a = expr(1); need(".."); n->b = expr(1); }

static Node *stmt(void) {
    int line = LINE; Node *n;
    if (is("let") || is("var")) {
        n = node(S_LET, line); n->mut = !strcmp(next(), "var"); n->name = name();
        if (eat(":")) n->type = type();
        need("="); n->a = expr(1); return n;
    }
    if (eat("if")) return if_(line);
    if (eat("while")) { n = node(S_WHILE, line); n->a = expr(1); n->list = block(); return n; }
    if (eat("for")) { n = node(S_FOR, line); range(n); n->list = block(); return n; }
    if (eat("parallel")) {
        n = node(S_PARALLEL, line); need("for"); range(n);
        if (is("sum")) {
            pos++;
            do { Node *v = node(E_VAR, LINE); v->name = name(); add(&n->other, v); } while (eat(","));
        }
        n->list = block(); return n;
    }
    if (eat("return")) { n = node(S_RETURN, line); if (KIND != T_NL && !is("}")) n->a = expr(1); return n; }
    if (eat("break")) return node(S_BREAK, line);
    if (eat("continue")) return node(S_CONTINUE, line);
    Node *e = expr(1);
    if (is("=") || is("+=") || is("-=") || is("*=") || is("/=")) {
        const char *op = next();
        n = node(S_ASSIGN, line); n->a = e; n->b = expr(1);
        if (op[1]) n->op = slice(op, 1);
        return n;
    }
    if (e->kind != E_CALL) fail(line, "this expression does nothing");
    n = node(S_EXPR, line); n->a = e; return n;
}

static List block(void) {
    List body = {0};
    enter();
    need("{"); skip();
    while (!eat("}")) {
        add(&body, stmt());
        if (!is("}") && KIND != T_NL) fail(LINE, "unexpected '%s'", shown());
        skip();
    }
    nesting--;
    return body;
}

Program parse(const char *src) {
    Program p = {0}; int cs = 0, cf = 0;
    lex(src); skip();
    while (KIND != T_EOF) {
        int line = LINE;
        if (eat("struct")) {
            StructDecl d = {0}; int cap = 0;
            d.line = line; d.name = name(); need("{"); skip();
            while (!eat("}")) {
                Field f; f.name = name(); need(":"); f.type = type(); eat(","); skip();
                d.f = grow(d.f, d.n, &cap, sizeof f); d.f[d.n++] = f;
            }
            bool twice = false;
            for (int i = 0; i < p.ns; i++) if (!strcmp(p.s[i].name, d.name)) twice = true;
            if (twice || !d.n) fail(line, "struct '%s' is empty or defined twice", d.name);
            p.s = grow(p.s, p.ns, &cs, sizeof d); p.s[p.ns++] = d;
        } else if (eat("fn")) {
            FnDecl d = {0}; int cap = 0;
            d.line = line; d.name = name(); need("(");
            while (!eat(")")) {
                Field f; f.name = name(); need(":"); f.type = type();
                d.p = grow(d.p, d.n, &cap, sizeof f); d.p[d.n++] = f;
                if (!is(")")) need(",");
            }
            if (eat("->")) d.ret = type();
            for (int i = 0; i < p.nf; i++) if (!strcmp(p.f[i].name, d.name)) fail(line, "function '%s' is defined twice", d.name);
            d.body = block();
            p.f = grow(p.f, p.nf, &cf, sizeof d); p.f[p.nf++] = d;
        } else fail(line, "only 'fn' and 'struct' are allowed at top level");
        skip();
    }
    return p;
}
