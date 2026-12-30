#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
int main(){ int64_t t=0; for(int r=0;r<100;r++){ int64_t *a=0; size_t n=0,cap=0; for(int64_t i=0;i<100000;i++){ if(n==cap){ cap=cap?cap*2:8; a=realloc(a,cap*sizeof *a); if(!a) return 1; } a[n++]=i; } while(n) t+=a[--n]; free(a); } printf("%lld\n",(long long)t); }
