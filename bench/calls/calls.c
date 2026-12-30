#include <stdio.h>
#include <stdint.h>
static int64_t walk(int64_t n, int64_t path){ if(n<2) return n+path%7; return walk(n-1,path*2)+walk(n-2,path*2+1); }
static volatile int64_t zero = 0;
int main(){ printf("%lld\n",(long long)walk(35,zero)); }
