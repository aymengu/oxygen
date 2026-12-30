#!/usr/bin/env python3
"""Lists and 'var' parameters in the native compiler, run under memory sanitizers."""
import os, subprocess, sys, tempfile

GOOD = ('''
struct P { x: int
  y: int }
fn bump(var n: int) -> int {
    n += 1
    return n
}
fn fill(var xs: [int], n: int) {
    for i in 0..n { push(xs, i) }
}
fn total(xs: [int]) -> int {
    var t = 0
    for i in 0..len(xs) { t += xs[i] }
    return t
}
fn move(var p: P) { p.x += 10 }
fn scoped(n: int) -> int {
    for i in 0..n {
        var tmp: [int] = [i, i]
        if i == 3 { continue }
        if i == 5 { break }
    }
    var keep: [int] = [7]
    return keep[0]
}
fn range(n: int) -> [int] {
    var out: [int] = []
    for i in 0..n {
        var tmp: [int] = range(0)
        push(out, i + len(tmp))
    }
    return out
}
fn pick(a: bool) -> [int] {
    var x: [int] = [1]
    var y: [int] = [2, 2]
    if a { return x }
    return y
}
fn pair(n: int) -> [int] { return [n, n + 1] }
fn chain() -> [int] { return pair(8) }
fn made() {
    var a = range(4)
    let b: [int] = chain()
    print(total(a), b[0], b[1], len(pick(true)), pick(false)[1])
    a = pick(false)
    a = range(total(a))
    range(5)
    print(len(a), total(range(10)), len([1]) + len(pair(1)))
    var i = 0
    while len(range(i)) < 3 { i += 1 }
    for j in 0..5 {
        let c = range(j)
        if j == 1 { continue }
        if len(c) == 3 { break }
    }
    print(i)
}
fn main() {
    made()
    var x = 1
    print(x + bump(x), x)
    var xs: [int] = []
    fill(xs, 1000)
    print(len(xs), total(xs), pop(xs), len(xs))
    xs[0] = 50
    xs[1] += 2
    bump(xs[2])
    print(xs[0], xs[1], xs[2])
    var ps: [P] = [P(1, 2)]
    push(ps, P(3, 4))
    move(ps[1])
    ps[0].y = 9
    print(ps[0].y, ps[1].x, scoped(10))
}
''', "6 8 9 1 2\n4 45 3\n3\n3 2\n1000 499500 999 999\n50 3 3\n9 13 7\n")

BAD = [  # source, expected message, exit code
    ('fn main() { var a: [int] = []\n let b = a }', 'cannot be copied', 1),
    ('fn main() { var a: [int] = []\n var b: [int] = []\n a = b }', 'cannot be copied', 1),
    ('fn f(a: [int]) { push(a, 1) }\nfn main() { }', "cannot change", 1),
    ('fn f(var a: int) { }\nfn main() { f(3) }', 'pass a variable', 1),
    ('fn f(var a: int) { }\nfn main() { let x = 1\n f(x) }', 'cannot change', 1),
    ('fn f(var a: [int], b: [int]) { }\nfn main() { var x: [int] = []\n f(x, x) }', 'another argument', 1),
    ('fn main() { var x: [int] = []\n parallel for i in 0..9 { push(x, i) } }', 'outer variable', 1),
    ('fn f(a: [int]) -> [int] { return a }\nfn main() { }', 'cannot return parameter', 1),
    ('fn f(var a: [int]) -> [int] { return a }\nfn main() { }', 'cannot return parameter', 1),
    ('fn f() -> [int] { return [1.5] }\nfn main() { }', 'list item', 1),
    ('struct S { a: [int] }\nfn main() { }', 'cannot hold a list', 1),
    ('fn main() { let x = [] }', 'needs a type', 1),
    ('fn main() { var x: [int] = []\n print(pop(x)) }', 'empty list', 101),
    ('fn main() { var x: [int] = [1]\n print(x[1]) }', 'out of bounds', 101),
]

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
env = {**os.environ, "OXY_CC": os.environ.get("OXY_CC", "gcc -fsanitize=address,undefined")}

def run(src, d):
    path = os.path.join(d, "t.og")
    open(path, "w").write(src)
    return subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path], capture_output=True, text=True, env=env)

failed = 0
with tempfile.TemporaryDirectory() as d:
    r = run(GOOD[0], d)
    if (r.returncode, r.stdout) != (0, GOOD[1]): failed += 1; print("FAIL good", r.returncode, r.stdout, r.stderr[:1500])
    for src, message, code in BAD:
        r = run(src, d)
        if r.returncode != code or message not in r.stderr: failed += 1; print("FAIL", message, r.returncode, r.stderr[:500])
print(f"{len(BAD) + 1 - failed} of {len(BAD) + 1} language tests passed")
sys.exit(bool(failed))
