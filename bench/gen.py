import os
B = {}
def add(name, **src): B[name] = src
add("primes",
 og="""fn is_prime(n: int) -> bool {
    if n < 2 {
        return false
    }
    var d = 2
    while d * d <= n {
        if n % d == 0 {
            return false
        }
        d += 1
    }
    return true
}

fn main() {
    var c = 0
    for n in 0..3_000_000 {
        if is_prime(n) {
            c += 1
        }
    }
    print(c)
}""",
 py="""def is_prime(n):
    if n < 2: return False
    d = 2
    while d * d <= n:
        if n % d == 0: return False
        d += 1
    return True
def main():
    c = 0
    for n in range(3000000):
        if is_prime(n): c += 1
    print(c)
main()""",
 c="""#include <stdio.h>
#include <stdbool.h>
#include <stdint.h>
static bool is_prime(int64_t n){ if(n<2) return false; for(int64_t d=2; d*d<=n; d++) if(n%d==0) return false; return true; }
int main(){ int64_t c=0; for(int64_t n=0;n<3000000;n++) if(is_prime(n)) c++; printf("%lld\\n",(long long)c); }""",
 js="""function isPrime(n){ if(n<2) return false; for(let d=2; d*d<=n; d++) if(n%d===0) return false; return true; }
let c=0; for(let n=0;n<3000000;n++) if(isPrime(n)) c++; console.log(c);""",
 java="""public class Main { static boolean isPrime(long n){ if(n<2) return false; for(long d=2; d*d<=n; d++) if(n%d==0) return false; return true; }
 public static void main(String[] a){ long c=0; for(long n=0;n<3000000;n++) if(isPrime(n)) c++; System.out.println(c); } }""")
add("loop",
 og="""fn main() {
    var t = 0
    var i = 0
    while i < 50_000_000 {
        t = (t + i * 3 + 7) % 1000003
        i += 1
    }
    print(t)
}""",
 py="""def main():
    t = 0
    i = 0
    while i < 50000000:
        t = (t + i * 3 + 7) % 1000003
        i += 1
    print(t)
main()""",
 c="""#include <stdio.h>
#include <stdint.h>
int main(){ int64_t t=0; for(int64_t i=0;i<50000000;i++) t=(t+i*3+7)%1000003; printf("%lld\\n",(long long)t); }""",
 js="""function main(){ let t=0; for(let i=0;i<50000000;i++) t=(t+i*3+7)%1000003; console.log(t); } main();""",
 )
add("calls",
 og="""fn fib(n: int) -> int {
    if n < 2 {
        return n
    }
    return fib(n - 1) + fib(n - 2)
}

fn main() {
    print(fib(35 + ZERO))
}""",
 py="""def fib(n):
    if n < 2: return n
    return fib(n-1) + fib(n-2)
print(fib(35 + ZERO))""",
 c="""#include <stdio.h>
#include <stdint.h>
static int64_t fib(int64_t n){ return n<2?n:fib(n-1)+fib(n-2); }
static volatile int zero = 0;
int main(){ printf("%lld\\n",(long long)fib(35 + ZERO)); }""",
 js="""function fib(n){ return n<2?n:fib(n-1)+fib(n-2); } console.log(fib(35 + ZERO));""",
 java="""public class Main { static long fib(long n){ return n<2?n:fib(n-1)+fib(n-2); }
 public static void main(String[] a){ System.out.println(fib(35 + ZERO)); } }""")
add("arrays",
 og="""fn main() {
    var total = 0
    for r in 0..200 {
        var comp = [false; 100000]
        for i in 2..100000 {
            if not comp[i] {
                total += 1
                var j = i * i
                while j < 100000 {
                    comp[j] = true
                    j += i
                }
            }
        }
    }
    print(total)
}""",
 py="""def main():
    total = 0
    for r in range(200):
        comp = [False] * 100000
        for i in range(2, 100000):
            if not comp[i]:
                total += 1
                j = i * i
                while j < 100000:
                    comp[j] = True
                    j += i
    print(total)
main()""",
 c="""#include <stdio.h>
#include <string.h>
#include <stdint.h>
int main(){ static int64_t comp[100000]; int64_t total=0; for(int r=0;r<200;r++){ memset(comp,0,sizeof comp); for(int64_t i=2;i<100000;i++) if(!comp[i]){ total++; for(int64_t j=i*i;j<100000;j+=i) comp[j]=1; } } printf("%lld\\n",(long long)total); }""",
 js="""function main(){ let total=0; for(let r=0;r<200;r++){ const comp=new Array(100000).fill(false); for(let i=2;i<100000;i++) if(!comp[i]){ total++; for(let j=i*i;j<100000;j+=i) comp[j]=true; } } console.log(total); } main();""",
 )
def add_rs(n, code): B[n]["rs"] = code
add_rs("primes", """fn is_prime(n: i64) -> bool { if n < 2 { return false; } let mut d = 2i64; while d * d <= n { if n % d == 0 { return false; } d += 1; } true }
fn main() { let mut c = 0i64; for n in 0..std::hint::black_box(3_000_000i64) { if is_prime(n) { c += 1; } } println!("{}", c); }""")
add_rs("loop", """fn main() { let mut t = 0i64; for i in 0..std::hint::black_box(50_000_000i64) { t = (t + i * 3 + 7) % 1000003; } println!("{}", t); }""")
add_rs("calls", """use std::hint::black_box;
fn fib(n: i64) -> i64 { if n < 2 { n } else { fib(n - 1) + fib(n - 2) } }
fn main() { println!("{}", fib(35 + black_box(0))); }""")
add_rs("arrays", """fn main() { let mut total = 0i64; for _ in 0..std::hint::black_box(200) { let mut comp = [false; 100000]; for i in 2..100000usize { if !comp[i] { total += 1; let mut j = i * i; while j < 100000 { comp[j] = true; j += i; } } } std::hint::black_box(&comp); } println!("{}", total); }""")
for n, s in B.items():
    os.makedirs(n, exist_ok=True)
    for ext, code in s.items():
        if ext == "java": continue
        code = code.replace("ZERO", {"og": "key()", "c": "zero", "js": "0", "py": "0", "rs": "black_box(0)"}[ext])
        open(f"{n}/{'Main' if ext=='java' else n}.{ext}", "w").write(code + "\n")
