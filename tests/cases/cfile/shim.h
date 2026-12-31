#include <stdint.h>
typedef struct Buffer Buffer;
int64_t divide(int64_t a, int64_t b);
int64_t remainder_of_last(void);
Buffer *buffer_new(int64_t size);
void buffer_set(Buffer *b, int64_t at, int64_t byte);
int64_t buffer_sum(Buffer *b);
const char *buffer_hex(Buffer *b);
void buffer_free(Buffer *b);
