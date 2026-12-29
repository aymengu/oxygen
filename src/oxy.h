/* Shared definitions for the Oxygen native bytecode compiler and VM. */
#ifndef OXY_H
#define OXY_H
#define __USE_MINGW_ANSI_STDIO 1
#include <stdint.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* ---- syntax tree ---- */
typedef enum {
    /* expressions */
    E_INT, E_FLOAT, E_STR, E_BOOL, E_VAR, E_NOT, E_NEG, E_BIN, E_ARRAY, E_REPEAT, E_INDEX, E_FIELD, E_CALL,
    /* statements */
    S_LET, S_ASSIGN, S_EXPR, S_IF, S_WHILE, S_FOR, S_PARALLEL, S_RETURN, S_BREAK, S_CONTINUE
} Kind;

typedef struct TypeRef { const char *name; struct TypeRef *elem; int64_t count; } TypeRef;
typedef struct Node Node;
typedef struct { Node **v; int n, cap; } List;
struct Node {
    Kind kind; int line;
    const char *name, *op;    /* identifier or string bytes; operator */
    int64_t ival; double fval;
    bool mut;
    TypeRef *type;
    Node *a, *b, *c;
    List list, other;         /* args/items/body; else-body or sum names */
};
typedef struct { const char *name; TypeRef *type; } Field;
typedef struct { const char *name; int line, n; Field *f; } StructDecl;
typedef struct { const char *name; int line, n; Field *p; TypeRef *ret; List body; } FnDecl;
typedef struct { StructDecl *s; int ns; FnDecl *f; int nf; } Program;

/* ---- bytecode ---- */
/* X(name, operand kinds): s=frame slot, j=jump target, n=number checked per opcode, -=unused */
#define OPCODES(X) \
    X(CONST,"sn--") X(MOV,"ss--") X(COPY,"ssn-") \
    X(ADD,"sss-") X(SUB,"sss-") X(MUL,"sss-") X(DIV,"sss-") X(MOD,"sss-") \
    X(FADD,"sss-") X(FSUB,"sss-") X(FMUL,"sss-") X(FDIV,"sss-") X(FNEG,"ss--") \
    X(EQ,"sss-") X(NE,"sss-") X(LT,"sss-") X(LE,"sss-") X(GT,"sss-") X(GE,"sss-") \
    X(FEQ,"sss-") X(FNE,"sss-") X(FLT,"sss-") X(FLE,"sss-") X(FGT,"sss-") X(FGE,"sss-") \
    X(NOT,"ss--") X(INC,"s---") X(JMP,"j---") X(JZ,"sj--") X(JNZ,"sj--") \
    X(LDX,"sssn") X(STX,"sssn") X(CHK,"sn--") X(LEA,"ss--") X(ELEM,"sssn") X(ADDK,"ssn-") \
    X(LOAD,"ssnn") X(STORE,"snsn") X(FILL,"ssnn") \
    X(CALL,"nss-") X(RET,"sn--") X(UNREACH,"----") \
    X(ITOF,"ss--") X(FTOI,"ss--") X(SQRT,"ss--") \
    X(PRINT,"sn--") X(SPACE,"----") X(NL,"----") \
    X(KEY,"s---") X(SLEEP,"s---") X(RANDOM,"ss--") X(CLEAR,"----") X(HOME,"----") \
    X(PAR,"ssn-") X(PAREND,"----")

typedef enum {
#define X(n, k) OP_##n,
    OPCODES(X)
#undef X
    OP_COUNT
} Op;

enum { PRINT_INT, PRINT_FLOAT, PRINT_BOOL, PRINT_STR };

typedef struct { int32_t op, a, b, c, d, line; } Ins;
typedef struct { char *name; int nslots, nparams, nret, ncode, cap; Ins *code; } Func;
typedef struct { int var, end, nsums; int *slot; int *is_float; } Par;
typedef struct {
    int nfuncs, main; Func *funcs;
    int nconsts, cconsts; int64_t *consts;
    int nstrs, cstrs; char **strs;
    int npars, cpars; Par *pars;
} Module;

void fail(int line, const char *fmt, ...);
void *xalloc(size_t n);
void *grow(void *p, int n, int *cap, size_t size);
Program parse(const char *src);
Module compile(Program *p);
void module_write(const Module *m, const char *path);
Module module_read(const char *path);
void module_verify(const Module *m);
void module_dump(const Module *m);
int vm_run(const Module *m);
#endif
