/* what extern cannot declare: an out parameter and a byte buffer */
#include <stdio.h>
#include <stdlib.h>
#include "shim.h"

struct Buffer { int64_t size; unsigned char data[]; };

static int64_t last_remainder;

static int64_t split_division(int64_t a, int64_t b, int64_t *rest) { *rest = a % b; return a / b; }
int64_t divide(int64_t a, int64_t b) { return split_division(a, b, &last_remainder); }
int64_t remainder_of_last(void) { return last_remainder; }

Buffer *buffer_new(int64_t size) {
    Buffer *b = calloc(1, sizeof *b + (size_t)size);
    if (b) b->size = size;
    return b;
}
void buffer_set(Buffer *b, int64_t at, int64_t byte) { if (at >= 0 && at < b->size) b->data[at] = (unsigned char)byte; }
int64_t buffer_sum(Buffer *b) {
    int64_t total = 0;
    for (int64_t i = 0; i < b->size; i++) total += b->data[i];
    return total;
}
const char *buffer_hex(Buffer *b) {
    static char out[65];
    int64_t n = b->size > 32 ? 32 : b->size;
    for (int64_t i = 0; i < n; i++) snprintf(out + 2 * i, 3, "%02x", b->data[i]);
    out[2 * n] = 0;
    return out;
}
void buffer_free(Buffer *b) { free(b); }
