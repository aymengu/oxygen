#include <unordered_map>
#include <cstdio>
#include <cstdint>
int main(){std::unordered_map<int64_t,int64_t> m; for(int64_t i=0;i<10000000;i++) m[((i % 2000000) * 2654435761LL) % 1000000007]++; printf("%zu %ld\n",m.size(),(long)m[0]);}
