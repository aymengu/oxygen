#include <stdio.h>
#include <string.h>
#include <stdint.h>
int main(){ static _Bool comp[100000]; int64_t total=0; for(int r=0;r<200;r++){ memset(comp,0,sizeof comp); for(int64_t i=2;i<100000;i++) if(!comp[i]){ total++; for(int64_t j=i*i;j<100000;j+=i) comp[j]=1; } } printf("%lld\n",(long long)total); }
