/* oxy: the native Oxygen compiler. */
#include "oxy.h"

static const char *source = "oxy";

void fail(int line, const char *fmt, ...) {
    va_list ap; va_start(ap, fmt);
    fprintf(stderr, "%s:%d: error: ", source, line);
    vfprintf(stderr, fmt, ap); fputc('\n', stderr);
    va_end(ap);
    exit(1);
}
void *xalloc(size_t n) {
    void *p = calloc(1, n ? n : 1);
    if (!p) { fprintf(stderr, "oxy: out of memory\n"); exit(1); }
    return p;
}
void *grow(void *p, int n, int *cap, size_t size) {
    if (n < *cap) return p;
    *cap = *cap ? *cap * 2 : 8;
    p = realloc(p, (size_t)*cap * size);
    if (!p) { fprintf(stderr, "oxy: out of memory\n"); exit(1); }
    return p;
}

static char *slurp(const char *path) {
    FILE *f = fopen(path, "rb");
    if (!f) { fprintf(stderr, "oxy: cannot open %s\n", path); exit(1); }
    char *s = NULL; size_t n = 0, cap = 0, got;
    do {
        if (cap - n < 4096) { cap = cap * 2 + 8192; s = realloc(s, cap); if (!s) exit(1); }
        got = fread(s + n, 1, cap - n - 1, f); n += got;
    } while (got);
    fclose(f);
    s[n] = 0;
    if (strlen(s) != n) { fprintf(stderr, "oxy: %s is not a text file\n", path); exit(1); }
    if (!strncmp(s, "\xEF\xBB\xBF", 3)) s += 3;
    return s;
}

static bool ends(const char *s, const char *suffix) {
    size_t n = strlen(s), k = strlen(suffix);
    return n > k && !strcmp(s + n - k, suffix);
}

int main(int argc, char **argv) {
    const char *usage = "usage: oxy run file.og|file.ogb\n       oxy build file.og [-o out.ogb]\n       oxy check file.og\n       oxy dis file.og|file.ogb\n";
    if (argc < 3) { fputs(usage, stderr); return 1; }
    const char *cmd = argv[1], *path = argv[2], *out = NULL;
    bool run = !strcmp(cmd, "run"), build = !strcmp(cmd, "build"), check = !strcmp(cmd, "check"), dis = !strcmp(cmd, "dis");
    for (int i = 3; i < argc; i++) {
        if (build && !strcmp(argv[i], "-o") && i + 1 < argc) out = argv[++i];
        else { fputs(usage, stderr); return 1; }
    }
    if (!run && !build && !check && !dis) { fputs(usage, stderr); return 1; }
    Module m;
    if ((run || dis) && ends(path, ".ogb")) m = module_read(path);
    else {
        if (!ends(path, ".og")) { fprintf(stderr, "oxy: source files end in .og\n"); return 1; }
        source = path;
        Program p = parse(slurp(path));
        m = compile(&p);
        module_verify(&m);
    }
    if (check) { puts("ok"); return 0; }
    if (dis) { module_dump(&m); return 0; }
    if (run) return vm_run(&m);
    if (!out) {
        char *o = xalloc(strlen(path) + 2);
        sprintf(o, "%sb", path);
        out = o;
    }
    module_write(&m, out);
    printf("wrote %s\n", out);
    return 0;
}
