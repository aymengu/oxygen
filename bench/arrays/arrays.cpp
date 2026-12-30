#include <array>
#include <cstdint>
#include <iostream>
int main(){ int64_t total=0; for(int r=0;r<200;r++){ std::array<bool,100000> comp{}; for(int64_t i=2;i<100000;i++) if(!comp[i]){ total++; for(int64_t j=i*i;j<100000;j+=i) comp[j]=true; } } std::cout << total << '\n'; }
