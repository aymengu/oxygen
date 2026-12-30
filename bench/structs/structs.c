#include <stdio.h>
#include <stdint.h>
typedef struct { int64_t x, y, vx, vy; } P;
static volatile int steps = 20000;
int main(){ static P ps[1000]; for(int i=0;i<1000;i++) ps[i]=(P){0,0,i%7,i%5}; int n=steps; for(int s=0;s<n;s++) for(int i=0;i<1000;i++){ ps[i].x+=ps[i].vx; ps[i].y+=ps[i].vy; } int64_t t=0; for(int i=0;i<1000;i++) t+=ps[i].x+ps[i].y; printf("%lld\n",(long long)t); }
