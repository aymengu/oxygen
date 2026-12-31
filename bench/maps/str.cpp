#include <unordered_map>
#include <string>
#include <cstdio>
#include <cstdint>
int main(){std::unordered_map<std::string,int64_t> m; for(int i=0;i<2000000;i++) m[std::to_string(i%50000)]++; printf("%zu %ld\n",m.size(),(long)m["7"]);}
