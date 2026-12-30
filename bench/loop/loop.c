#include <stdio.h>
#include <stdint.h>
int main(){ int64_t t=0; for(int64_t i=0;i<50000000;i++) t=(t+i*3+7)%1000003; printf("%lld\n",(long long)t); }
