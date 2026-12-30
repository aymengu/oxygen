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
struct Bag { items: [int]
  n: int }
struct Outer { bag: Bag
  tag: int }
fn size(b: Bag) -> int { return len(b.items) + b.n }
fn add(var b: Bag, v: int) { push(b.items, v) }
fn reset(var b: Bag) { b = Bag([0], 0) }
fn bags() {
    var b = Bag([1, 2], 10)
    push(b.items, 3)
    add(b, 4)
    b.items[0] = 9
    print(size(b), b.items[0], pop(b.items), len(b.items))
    b.items = range(b.items[0])
    print(len(b.items), size(Bag(chain(), 1)), len(Bag([], 0).items))
    b = Bag(range(len(b.items)), 2)
    var o = Outer(Bag([5], 1), 7)
    add(o.bag, 6)
    o.bag = Bag(pair(1), o.tag)
}
fn more() {
    var o = Outer(Bag([5], 1), 7)
    add(o.bag, 6)
    reset(o.bag)
    print(size(o.bag), size(Outer(Bag([1, 1], 1), 0).bag))
    for i in 0..5 {
        let t = Outer(Bag(range(i), i), i)
        if i == 1 { continue }
        if i == 3 { break }
    }
    Bag([1], 1)
}
fn make(n: int) -> Bag {
    var b = Bag(range(n), n)
    if n > 2 { return b }
    if n == 2 { return Bag(pair(n), 0) }
    return make(n + 2)
}
fn wrap(n: int) -> Outer {
    var o = Outer(make(n), n)
    return o
}
fn returns() {
    var a = make(3)
    let b = wrap(0)
    print(size(a), size(b.bag), b.tag, make(2).items[1])
    a = make(5)
    var o = Outer(make(4), 1)
    o.bag = make(1)
    print(size(a), size(o.bag), size(make(0)))
    for i in 0..4 { wrap(i) }
}
fn main() {
    returns()
    bags()
    more()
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
''', "6 2 0 3\n10 6 2\n14 9 4 3\n9 3 0\n1 3\n6 8 9 1 2\n4 45 3\n3\n3 2\n1000 499500 999 999\n50 3 3\n9 13 7\n")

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
    ('struct S { a: [int] }\nfn main() { let a = S([1])\n let b = a }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var a = S([1])\n var b = S([])\n a = b }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var x: [int] = []\n let a = S(x) }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { let a = S([1])\n let x = a.a }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn f(s: S) -> [int] { return s.a }\nfn main() { }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn f(s: S) -> S { return s }\nfn main() { }', 'cannot return parameter', 1),
    ('struct S { a: [int] }\nstruct T { s: S }\nfn f() -> S { let t = T(S([]))\n return t.s }\nfn main() { }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var x: [S] = [] }', 'cannot hold a struct', 1),
    ('struct S { a: [int] }\nfn main() { let x = [S([])] }', 'cannot hold a struct', 1),
    ('struct S { a: [int] }\nfn f(s: S) { push(s.a, 1) }\nfn main() { }', 'cannot change', 1),
    ('struct S { a: [int] }\nfn g(var s: S) -> int { return 1 }\nfn f(s: S, n: int) {}\nfn main() { var s = S([1])\n f(s, g(s)) }', 'cannot be copied', 1),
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
