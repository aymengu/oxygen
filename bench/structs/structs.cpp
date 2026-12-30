#include <array>
#include <cstdint>
#include <iostream>
struct P { int64_t x, y, vx, vy; };
static volatile int steps = 20000;
int main(){ std::array<P,1000> ps{}; for(int i=0;i<1000;i++) ps[i]={0,0,i%7,i%5}; int n=steps; for(int s=0;s<n;s++) for(auto &p: ps){ p.x+=p.vx; p.y+=p.vy; } int64_t t=0; for(auto &p: ps) t+=p.x+p.y; std::cout << t << '\n'; }
