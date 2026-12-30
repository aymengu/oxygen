#include <cstdint>
#include <iostream>
#include <vector>
int main(){ int64_t t=0; for(int r=0;r<100;r++){ std::vector<int64_t> a; for(int64_t i=0;i<100000;i++) a.push_back(i); while(!a.empty()){ t+=a.back(); a.pop_back(); } } std::cout << t << '\n'; }
