#!/usr/bin/env python3
"""Lists and 'var' parameters in the native compiler, run under memory sanitizers."""
import re, os, subprocess, sys, tempfile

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
struct Shelf { bags: [Bag] }
fn bag(n: int) -> Bag { return Bag(range(n), n) }
fn single() -> [Bag] { return [bag(1)] }
fn shelf() -> [Bag] {
    var s: [Bag] = [bag(1), bag(2)]
    for i in 3..40 { push(s, bag(i)) }
    return s
}
fn lists_of_structs() {
    var s = shelf()
    push(s[0].items, 7)
    add(s[1], 8)
    s[2] = bag(5)
    let last = pop(s)
    print(len(s), size(s[0]), size(s[1]), size(s[2]), size(last), s[3].items[3])
    var t: [Bag] = []
    push(t, pop(s))
    push(t, bag(2))
    pop(s)
    s = single()
    var h = Shelf([bag(2), bag(3)])
    push(h.bags, pop(t))
    push(h.bags[0].items, 1)
    h.bags[1] = pop(h.bags)
    var hs: [Shelf] = [Shelf([]), Shelf(shelf())]
    push(hs[0].bags, bag(4))
    print(len(s), len(t), len(h.bags), size(h.bags[0]), size(h.bags[1]), size(hs[0].bags[0]), len(hs[1].bags))
}
fn main() {
    lists_of_structs()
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
''', "38 3 5 10 78 3\n1 1 2 5 4 8 39\n6 2 0 3\n10 6 2\n14 9 4 3\n9 3 0\n1 3\n6 8 9 1 2\n4 45 3\n3\n3 2\n1000 499500 999 999\n50 3 3\n9 13 7\n")

# run with counted literals, so a missing retain or release shows up in the sanitizers
STRINGS = ('''
fn pick(a: bool) -> str {
    let x = "left"
    var y = "right"
    if a { return x }
    return y[1..4]
}
fn swap(var a: str, var b: str) {
    let t = a
    a = b
    b = t
}
fn head(s: str) -> str { return s[0..2] }
struct N { name: str
  tags: [str; 2] }
struct Box { items: [str]
  label: str }
fn make(n: str) -> N { return N(n, [n, "t"]) }
fn words() -> [str] { return ["a", "bb"] }
fn containers() {
    var n = make("ann")
    var m = n
    m.name = "bob"
    m.tags[0] = m.name
    n = n
    var arr = [n, m]
    arr[0] = arr[1]
    let rep = [n; 3]
    var xs = words()
    push(xs, xs[0])
    push(xs, n.name)
    xs[0] = xs[1]
    let last = pop(xs)
    pop(xs)
    print(n.name, m.tags[0], arr[0].name, rep[2].tags[1], xs[0], len(xs), last, make("z").name)
    var people: [N] = [n]
    push(people, make("cy"))
    push(people, people[0])
    people[1] = people[0]
    print(pop(people).name, people[1].name, len(people))
    var b = Box(words(), "box")
    push(b.items, b.label)
    b.label = b.items[1]
    var boxes: [Box] = [Box(words(), "q")]
    push(boxes, Box([b.label], "r"))
    boxes[0] = Box(words(), pop(b.items))
    let gone = pop(boxes)
    print(b.label, len(b.items), boxes[0].label, gone.items[0])
}
fn main() {
    containers()
    var s = "hello"
    s = s
    s = s[1..len(s)]
    var u = head("world")
    swap(s, u)
    print(s, u, pick(true), pick(false), head(pick(true)), s == "wo")
    for i in 0..5 {
        let w = pick(i > 2)[0..1]
        if i == 1 { continue }
        if i == 3 { break }
        u = w
    }
    head("unused")
    print(u, "lit"[1..3])
}
''', "ann bob bob t bb 2 ann z\nann ann 2\nbb 2 box bb\nwo ello left igh le true\ni it\n")

# joined strings are real heap strings, also shared between threads
JOIN = ('''
struct P { name: str }
fn greet(n: str) -> str { return "hi " + n }
fn main() {
    let base = "ab" + "cd"
    var s = ""
    for i in 0..5 { s += base[i % 4..i % 4 + 1] }
    s += s
    var names = [base + "!", greet(base)]
    var xs: [str] = []
    push(xs, s + "?")
    var p = P(greet("x" + "y"))
    p.name += "z"
    var total = 0
    parallel for i in 0..20000 sum total {
        let a = base
        let b = a + names[i % 2]
        let q = P(b)
        total += len(q.name) + len(p.name)
    }
    print(s, names[1], pop(xs), p.name, total, (base + "e")[4], greet(base) == "hi abcd")
}
''', "abcdaabcda hi abcd abcdaabcda? hi xyz 320000 101 true\n")

# strings inside enums, also run with counted literals
ENUMS = ('''
struct N { name: str }
enum E { Text(str), Two(str, str), Named(N), Num(int), Nothing }
struct Holder { e: E }
fn dump(e: E) {
    match e {
        Text(a) { print(a) }
        Two(a, b) { print(a + b) }
        Named(n) { print(n.name) }
        Num(i) { print(i) }
        Nothing { print("-") }
    }
}
fn make(a: str) -> E { return Two(a, a + "!") }
fn inner(e: E) -> str {
    match e {
        Text(a) { return a }
        Two(a, b) { return b }
        Named(n) { return n.name }
        Num(i) { return str(i) }
        Nothing { return "" }
    }
}
fn wipe(var e: E) -> int {
    e = Nothing
    return 0
}
fn pair(e: E, n: int) { dump(e) }
fn main() {
    var e = Text("he" + "llo")
    let kept = e
    match e {
        Text(a) {
            e = Nothing
            print(a)
        }
        Two(a, b) {}
        Named(n) {}
        Num(i) {}
        Nothing {}
    }
    dump(e)
    dump(kept)
    e = make("x")
    e = e
    dump(e)
    print(inner(make("y")))
    var f = Named(N("n" + "m"))
    pair(f, wipe(f))
    dump(f)
    var xs: [E] = [Text("a"), make("b")]
    push(xs, Num(7))
    push(xs, xs[0])
    xs[0] = xs[1]
    let last = pop(xs)
    dump(last)
    for i in 0..len(xs) { dump(xs[i]) }
    let arr = [make("z"); 3]
    dump(arr[2])
    var h = Holder(Text("h" + "1"))
    let h2 = h
    h.e = Num(2)
    dump(h.e)
    dump(h2.e)
    for i in 0..3 {
        match make(str(i)) {
            Two(a, b) {
                if i == 0 { continue }
                print(b)
                break
            }
            Text(a) {}
            Named(n) {}
            Num(k) {}
            Nothing {}
        }
    }
}
''', 'hello\n-\nhello\nxx!\ny!\nnm\n-\na\nbb!\nbb!\n7\nzz!\n2\nh1\n1!\n')

# enums that own lists: every buffer must be freed exactly once
OWNING = ('''
struct Bag { items: [int]
  name: str }
struct Holder { e: E }
enum E { Nums([int]), Words([str], str), Packed(Bag), Nothing }
fn make() -> [int] { return [1, 2, 3] }
fn bag() -> Bag { return Bag([4], "b" + "g") }
fn holder() -> Holder { return Holder(Nums([9])) }
fn look(e: E) {}
fn reset(var e: E) { e = Nums(make()) }
fn main() {
    var a = Nums([1, 2])
    a = Nothing
    a = Words(["x" + "y"], "z" + "w")
    reset(a)
    reset(a)
    look(a)
    look(Packed(bag()))
    Nums(make())
    var h = Holder(Nothing)
    h.e = Packed(Bag([], "n" + "m"))
    h.e = Nums([])
    h = holder()
    var hs: [Holder] = [holder()]
    push(hs, Holder(Words([], "q" + "r")))
    let last = pop(hs)
    for i in 0..100 {
        var t = Packed(bag())
        if i == 50 { break }
        if i % 2 == 0 { continue }
        t = Nothing
    }
    print("done")
}
''', 'done\n')

# match borrows enums that own lists: nothing may be freed twice or leaked
BORROW = ('''
struct Bag { items: [int] }
struct H { e: E
  n: int }
enum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }
fn grow(var e: E) -> int { e = Nothing
  return 0 }
fn touch(var h: H) {}
fn sum(xs: [int]) -> int {
    var t = 0
    for i in 0..len(xs) { t += xs[i] }
    return t
}
fn read(e: E) -> int {
    match e {
        Nums(v) { return sum(v) + len(v) }
        Packed(b) { return sum(b.items) }
        Words(s, w) {
            print(s + w[0])
            return len(w)
        }
        Nothing { return 0 }
    }
}
fn name(e: E) -> str {
    match e {
        Nums(v) { return "nums" }
        Packed(b) { return "packed" }
        Words(s, w) { return s }
        Nothing { return "nothing" }
    }
}
fn main() {
    var a = Nums([1, 2])
    print(read(a))
    match a {
        Nums(v) {
            match a {
                Nums(u) { print(u[0] + v[1]) }
                Packed(b) {}
                Words(s, w) {}
                Nothing {}
            }
            print(read(a))
        }
        Packed(b) {}
        Words(s, w) {}
        Nothing {}
    }
    a = Words("x" + "y", ["z" + "w"])
    print(read(a))
    print(name(a))
    var h = H(Packed(Bag([5, 6])), 0)
    print(read(h.e))
    var hs: [H] = [H(Nums([7]), 1)]
    for i in 0..3 {
        match hs[0].e {
            Nums(v) {
                if i == 0 { continue }
                print(v[0])
                break
            }
            Packed(b) {}
            Words(s, w) {}
            Nothing {}
        }
    }
    match Nums([4, 4]) {
        Nums(v) { print(sum(v)) }
        Packed(b) {}
        Words(s, w) {}
        Nothing {}
    }
    a = Nothing
    print(read(a))
}
''', '5\n3\n5\nxyzw\n1\nxy\n11\n7\n8\n0\n')

# enums that own lists are moved into lists, out of them and out of functions
MOVES = ('''
struct H { e: E }
enum E { Nums([int]), Words([str]), Nothing }
fn make(n: int) -> E {
    if n == 0 { return Nothing }
    if n == 1 { return Words(["a" + "b"]) }
    var out = Nums([n, n + 1])
    return out
}
fn all(n: int) -> [E] {
    var xs: [E] = [Nothing, make(1)]
    for i in 0..n { push(xs, make(i)) }
    return xs
}
fn pick() -> E {
    var a = Nums([8])
    match a {
        Nums(v) { return a }
        Words(w) {}
        Nothing {}
    }
    return Nothing
}
fn dump(e: E) {
    match e {
        Nums(v) { print(v[0]) }
        Words(w) { print(w[0]) }
        Nothing { print("-") }
    }
}
fn main() {
    var xs = all(4)
    for i in 0..len(xs) { dump(xs[i]) }
    push(xs, Nothing)
    xs[0] = pop(xs)
    xs[1] = make(5)
    let last = pop(xs)
    dump(last)
    dump(xs[1])
    pop(xs)
    make(3)
    xs = all(1)
    print(len(xs))
    dump(pick())
    var hs: [H] = [H(make(2))]
    hs[0].e = pop(xs)
    dump(hs[0].e)
    match make(7) {
        Nums(v) { print(v[1]) }
        Words(w) {}
        Nothing {}
    }
}
''', '-\nab\n-\nab\n2\n3\n3\n5\n3\n8\n-\n8\n')

# 'let' naming a part of a value: nothing is copied, and nothing may be freed twice or read after it moved
PARTS = ('''
struct Item { name: str, tags: [str] }
struct Graph { adj: [[int]] }
struct Box { item: Item }
fn count(xs: [str]) -> int { return len(xs) }
fn first_tags(items: [Item]) -> [str] {
    let it = items[0]
    return copy(it.tags)
}
fn main() {
    var items = [Item("a", ["x"]), Item("b", ["y", "z"])]
    let it = items[0]
    print(it.name, it.tags, count(it.tags), it)
    items.push(Item("c", []))          // fine: 'it' is not used again
    var g = Graph([[1, 2], [0], [0]])
    for v in 0..3 {
        let next = g.adj[v]
        for u in next { print(v, u) }
        g.adj[v].push(v)
    }
    let box = Box(Item("n" + str(1), ["q" + str(2)]))
    let inner = box.item
    let tags = inner.tags
    print(inner.name, tags, first_tags(items))
    var m: {str: [str]} = {"k": ["v" + str(3)]}
    let vals = m["k"]
    print(vals)
    m["j"] = []
    let second: Item = items[1]
    print(second.tags.map(fn(t) { return t + second.name }))
    for i in 0..len(items) { let x = items[i]; print(x.name) }
    more()
}
struct Bag { items: [Item] }
enum Tree { Leaf(int), Node([Tree]) }
fn grow(var bag: Bag, i: int) {
    let it = bag.items[i]
    let name = it.name + "+"
    let tag = "" + name
    bag.items.push(Item(name, [tag]))
    for k in 0..20 { let last = bag.items[len(bag.items) - 1]
        let n = last.name
        bag.items.push(Item(n + str(k), ["t" + str(k)])) }
}
fn find(bag: Bag) -> int {
    for i in 0..len(bag.items) {
        let it = bag.items[i]
        if len(it.tags) > 0 { return len(it.name) }
    }
    return -1
}
fn more() {
    var bag = Bag([Item("a" + str(1), ["x" + str(2)])])
    grow(bag, 0)
    print(find(bag), len(bag.items))
    var t = Node([Node([Leaf(1)]), Leaf(2)])
    match t {
        Node(kids) { let first = kids[0]
            print(first) }
        Leaf(v) { print(v) }
    }
    t = Leaf(3)
    var m: {str: [Item]} = {}
    m["a"] = [Item("q" + str(1), ["z" + str(2)])]
    for k, v in m { let head = v[0]
        let tg = head.tags
        print(k, head.name, tg) }
    let group = m["a"]
    for x in group { print(x.name, f"{x.tags}") }
    m["b"] = []
    var total = 0
    parallel for i in 0..200 sum total { let x = bag.items[i % len(bag.items)]
        total += len(x.name) }
    print(total)
    var sets = [{1, 2}]
    let s = sets[0]
    print(s, 1 in s)
    sets = []
    var deep = [[[str(1) + "a"]]]
    let a = deep[0]
    let b = a[0]
    print(b, a)

}
''', 'a ["x"] 1 Item("a", ["x"])\n0 1\n0 2\n1 0\n2 0\nn1 ["q2"] ["x"]\n["v3"]\n["yb", "zb"]\na\nb\nc\n2 22\nNode([Leaf(1)])\na q1 ["z2"]\nq1 ["z2"]\n2975\n{1, 2} true\n["1a"] [["1a"]]\n')

BAD = [  # source, expected message, exit code
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n xs.push(I([]))\n print(it) }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n xs = []\n print(it) }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n xs[0].tags.push("b")\n print(it) }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n print(it, xs.pop()) }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n ch(xs[0].tags)\n print(it) }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n let t = it.tags\n xs.clear()\n print(t) }', "while 't' still names", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n for i in 0..2 { print(it)\n xs.push(I([])) } }', "cannot change while", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n it.tags.push("b") }', "only reads a part", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n ch(it.tags) }', "only reads a part", 1),
    ('struct I { tags: [str] }\nfn ch(var t: [str]) {}\nfn main() { var xs = [I(["a"])]\n let it = xs[0]\n xs.push(it) }', "cannot be copied", 1),
    ('fn f(x: [[int]]) -> [int] { let a = x[0]\n return a }\nfn main() {}', 'return copy(a)', 1),
    ('fn main() { var m: {int: int} = {}\nfor k in m { set(m, k, 1) } }', "cannot change while 'for'", 1),
    ('fn main() { var m: {int: int} = {}\nfor k in m { del(m, k) } }', "cannot change while 'for'", 1),
    ('fn main() { let m: {int: int} = {}\ndel(m, 1) }', "cannot change", 1),
    ('fn main() { var m: {str: int} = {}\ndel(m, 1) }', "expected str", 1),
    ('fn main() { var m: {str: int} = {}\\nlet n = m }'.replace(chr(92)+'n', chr(10)), 'cannot be copied', 1),
    ('fn main() { let m: {str: int} = {}\\nset(m, "a", 1) }'.replace(chr(92)+'n', chr(10)), 'cannot change', 1),
    ('fn main() { var m: {str: int} = {}\\nset(m, 1, 1) }'.replace(chr(92)+'n', chr(10)), 'expected str', 1),
    ('fn main() { var m: {str: int} = {}\\nset(m, "a", "b") }'.replace(chr(92)+'n', chr(10)), 'expected int', 1),
    ('fn main() { var m: {float: int} = {} }'.replace(chr(92)+'n', chr(10)), 'keys must be int or str', 1),
    ('fn main() { var m: {int: {int: int}} = {} }'.replace(chr(92)+'n', chr(10)), 'cannot hold maps', 1),
    ('struct S { m: {str: S} }\\nfn main() { }'.replace(chr(92)+'n', chr(10)), 'cannot hold itself through a map', 1),
    ('fn main() { var a: [{int: int}; 2] = [] }'.replace(chr(92)+'n', chr(10)), 'cannot be stored in an array', 1),
    ('fn f(m: {int: int}) -> {int: int} { return m }\\nfn main() { }'.replace(chr(92)+'n', chr(10)), 'cannot return parameter', 1),
    ('fn main() { var m: {str: int} = {}\\nprint(m["a"]) }'.replace(chr(92)+'n', chr(10)), 'missing key', 101),
    ('fn main() { let m = {} }'.replace(chr(92)+'n', chr(10)), 'with a type', 1),
    ('fn f(m: {str: int}) { set(m, "a", 1) }\\nfn main() { }'.replace(chr(92)+'n', chr(10)), 'cannot change', 1),
    ('fn main() { var m: {str: int} = {}\\nparallel for i in 0..2 { set(m, "a", i) } }'.replace(chr(92)+'n', chr(10)), 'cannot change outer variable', 1),
    ('fn main() { let a = [2, 1]\nsort(a) }', "cannot change", 1),
    ('fn main() { var a: [bool] = [true]\nsort(a) }', "needs a list or array of int, float or str", 1),
    ('fn main() { var a = [2, 1]\nfor x in a { sort(a) } }', "cannot change while 'for'", 1),
    ('fn main() { sort([2, 1]) }', "cannot assign to this", 1),
    ('fn main() { print(float("abc")) }', "not a number", 101),
    ('fn main() { print(float("1e999")) }', "does not fit in float", 101),
    ('fn main() { print(is_float(1)) }', "expected str", 1),
    ('fn main() { let a = split("a", "") }', "needs a separator", 101),
    ('fn main() { let a = split("a") }', "takes 2 values", 1),
    ('fn main() { let a = split(1, "a") }', "expected str", 1),
    ('fn say() { print(1) }\nfn main() { parallel for i in 0..2 { say() } }', "'say' calls print()", 1),
    ('fn roll() -> int { return random(6) }\nfn mid() -> int { return roll() }\nfn main() { var t = 0\nparallel for i in 0..2 sum t { t += mid() } }', "'mid' calls random()", 1),
    ('fn a(n: int) { if n > 0 { b(n - 1) } }\nfn b(n: int) { a(n)\nlet s = input() }\nfn main() { parallel for i in 0..2 { a(i) } }', "'a' calls input()", 1),
    ('fn f() -> int { while true { break } }\nfn main() { print(f()) }', "does not return a value", 1),
    ('fn f() -> int { while true { if true { break } } }\nfn main() { print(f()) }', "does not return a value", 1),
    ('struct P { x: int, x: int }\nfn main() { }', "has the field 'x' twice", 1),
    ('fn main() { let y = [1; -1] }', 'a repeat count cannot be negative', 1),
    ('let N = 2\nfn main() { var y: [int] = [1; N - 3] }', 'a repeat count cannot be negative', 1),
    ('fn main() { if true && false { } }', "write 'and'", 1),
    ('fn main() { let count = 1\nprint(cont) }', "did you mean 'count'", 1),
    ('fn main() { x = 1 }', 'declare a new one with  var x = ...', 1),
    ('fn main() { var count = 1\ncout = 2 }', "did you mean 'count'", 1),
    ('fn main() { var x = 1\nx := 2 }', "there is no ':='", 1),
    ('fn main() { x: int = 1 }', 'declare it with  let x: type', 1),
    ('fn main() { const A = 1 }', "there is no 'const'", 1),
    ('fn main() { mut x = 1 }', "there is no 'mut'", 1),
    ('struct P { x: int\n y: int = 1 }\nfn main() { print(P()) }', "needs a value for 'x'", 1),
    ('struct P { x: int = y }\nfn main() { let y = 5\n print(P(), y) }', "must be a fixed value", 1),
    ('struct P { x: int = "a" }\nfn main() { print(P()) }', "expected int, got str", 1),
    ('struct P { x: [int] }\nfn f(var a: P, b: P) { a.x.push(1)\n print(b) }\nfn main() { var p = P([1])\n f(p, p) }', "cannot also appear in another argument", 1),
    ('struct P { x: int\n y: int }\nfn main() { print(P(y: 1, x: 2)) }', "is out of order", 1),
    ('struct P { x: int }\nfn main() { print(P(z: 1)) }', "has no field 'z'", 1),
    ('fn f(a: int) {}\nfn main() { f(a: 1) }', "only a struct can be built with names", 1),
    ("fn main() { print('ab') }", "one ASCII character", 1),
    ('fn main() { switch 1 { } }', 'use match', 1),
    ('fn main() { try { } }', 'there are no exceptions', 1),
    ('fn main() { print "hi" }', 'print needs brackets', 1),
    ('fn main() { let x = 2 ** 3 }', 'write pow(a, b)', 1),
    ('fn main() { var x: int[] = [] }', 'a list type is written [int]', 1),
    ('fn main() { var x: list<int> = [] }', 'a list type is written [int]', 1),
    ('fn main() { let t = (1, 2) }', 'there are no tuples', 1),
    ('fn main() { for x in 5 { } }', "needs a range (0..n), a list, an array or a map", 1),
    ('fn main() { var a: [int] = [1]\nfor x in a { push(a, x) } }', "cannot change while 'for'", 1),
    ('fn main() { var a = [1, 2]\nfor x in a { a[0] = x } }', "cannot change while 'for'", 1),
    ('fn f(var a: [int]) { }\nfn main() { var a: [int] = [1]\nfor x in a { f(a) } }', "cannot change while 'for'", 1),
    ('fn main() { for x in [1] { x = 2 } }', "cannot change", 1),
    ('struct B { v: [int] }\nfn main() { var a: [B] = [B([1])]\nfor b in a { let c = b } }', "cannot be copied", 1),
    ('fn main() { print(%s) }' % "+".join(["1"] * 100000), "nested too deeply", 1),
    ('enum E { A, B }\nfn main() { match A { A {} } }', 'missing B', 1),
    ('enum E { A([int; 2]) }\nfn main() { }', 'can only hold', 1),
    ('enum E { A([int]), B }\nfn main() { let a = B\n let b = a }', 'cannot be copied', 1),
    ('enum E { A([int]) }\nfn main() { var x: [int] = [1]\n let a = A(x)\n print(x) }', 'cannot be copied', 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var a = Nums([1])\n match a { Nums(v) { a = Nothing } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var a = Nums([1])\n match a { Nums(v) { print(grow(a)) } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var h = H(Nums([1]), 0)\n match h.e { Nums(v) { h.n = 1 } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var h = H(Nums([1]), 0)\n match h.e { Nums(v) { touch(h) } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var hs: [H] = [H(Nums([1]), 0)]\n match hs[0].e { Nums(v) { let p = pop(hs) } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var hs: [H] = [H(Nums([1]), 0)]\n match hs[0].e { Nums(v) { push(hs, H(Nothing, 1)) } Packed(b) {} Words(s, w) {} Nothing {} } }', "while 'match'", 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var a = Nums([1])\n match a { Nums(v) { push(v, 2) } Packed(b) {} Words(s, w) {} Nothing {} } }', 'cannot change', 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var a = Nums([1])\n match a { Nums(v) { let c = v } Packed(b) {} Words(s, w) {} Nothing {} } }', 'cannot be copied', 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn main() { var a = Nums([1])\n match a { Nums(v) { var x: [[int]; 2] = [] } Packed(b) {} Words(s, w) {} Nothing {} } }', 'cannot hold lists', 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn f(e: E) -> [int] { match e { Nums(v) { return v } Packed(b) {} Words(s, w) {} Nothing {} }\n return [] }\nfn main() {  }', 'matched value', 1),
    ('struct Bag { items: [int] }\nstruct H { e: E\n  n: int }\nenum E { Nums([int]), Packed(Bag), Words(str, [str]), Nothing }\nfn grow(var e: E) -> int { e = Nothing\n  return 0 }\nfn touch(var h: H) {}\nfn f() -> [int] { var e = Nums([1])\n match e { Nums(v) { return v } Packed(b) {} Words(s, w) {} Nothing {} }\n return [] }\nfn main() {  }', 'matched value', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var a = Nums([1])\n var x: [E] = []\n push(x, a)\n print(a) }', 'cannot be copied', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var a = Nums([1])\n var x: [E] = [a] }', 'cannot be copied', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var x: [E] = [Nothing]\n var a = x[0] }', "'var' cannot name a part", 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var x: [E] = [Nothing]\n push(x, x[0]) }', 'cannot be copied', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn f(e: E) -> E { return e }\nfn main() { }', 'cannot return parameter', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn f(x: [E]) -> E { return x[0] }\nfn main() { }', 'cannot be copied', 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var x: [E] = [Nothing]\n match x[0] { Nums(v) { push(x, Nothing) } Words(w) {} Nothing {} } }', "while 'match'", 1),
    ('struct H { e: E }\nenum E { Nums([int]), Words([str]), Nothing }\nfn main() { var x: [E] = [Nothing]\n match x[0] { Nums(v) { x[0] = Nothing } Words(w) {} Nothing {} } }', "while 'match'", 1),
    ('struct E { a: E }\nfn main() { }', 'contains itself', 1),
    ('enum E { A([int]), B }\nfn g(var e: E) -> int { e = B\n return 0 }\nfn f(e: E, n: int) {}\nfn main() { var e = A([1])\n f(e, g(e)) }', 'cannot be copied', 1),
    ('fn main() { let a = "x" + 1 }', 'matching types', 1),
    ('fn main() { let a = "x" - "y" }', 'does not work on str', 1),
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
    ('struct S { a: [int] }\nfn main() { var x: [int] = []\n let a = S(x)\n print(x) }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { let a = S([1])\n var x = a.a }', "'var' cannot name a part", 1),
    ('struct S { a: [int] }\nfn f(s: S) -> [int] { return s.a }\nfn main() { }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn f(s: S) -> S { return s }\nfn main() { }', 'cannot return parameter', 1),
    ('struct S { a: [int] }\nstruct T { s: S }\nfn f() -> S { let t = T(S([]))\n return t.s }\nfn main() { }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var s = S([])\n var x: [S] = []\n push(x, s)\n print(s) }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var s = S([])\n var x: [S] = [s] }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { var x: [S] = [S([])]\n var y = x[0] }', "'var' cannot name a part", 1),
    ('struct S { a: [int] }\nfn main() { var x: [S] = [S([])]\n push(x, x[0]) }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn f(x: [S]) -> S { return x[0] }\nfn main() { }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn g(var x: [S]) -> int { pop(x)\n return 0 }\nfn main() { var x: [S] = [S([1])]\n print(x[0].a[g(x)]) }', 'while one of its elements', 1),
    ('struct S { a: [int] }\nfn g(var x: [S]) -> int { pop(x)\n return 0 }\nfn main() { var x: [S] = [S([1])]\n x[0].a[g(x)] = 2 }', 'while one of its elements', 1),
    ('struct S { a: [int] }\nfn g(var x: [S]) -> int { pop(x)\n return 0 }\nfn f(s: S, n: int) {}\nfn main() { var x: [S] = [S([1])]\n f(x[0], g(x)) }', 'cannot be copied', 1),
    ('struct S { a: [int] }\nfn main() { let x: [S; 1] = [S([])] }', 'cannot hold a value', 1),
    ('struct S { a: [int] }\nfn f(s: S) { push(s.a, 1) }\nfn main() { }', 'cannot change', 1),
    ('struct S { a: [int] }\nfn g(var s: S) -> int { return 1 }\nfn f(s: S, n: int) {}\nfn main() { var s = S([1])\n f(s, g(s)) }', 'cannot be copied', 1),
    ('fn main() { let x = [] }', 'needs a type', 1),
    ('struct V { x: int }\nfn main() { var vs = [V(1)]\n for v in vs { v.x += 1 } }', 'write  for var v in vs', 1),
    ('fn main() { let t = "abc"\n print(t[0] == "a") }', 'for one character write s[i..i+1]', 1),
    ('fn main() { var t = 0.5\n for i in 0..3 { t += i } }', 'write float(x) around the int', 1),
    ('fn main() { var xs = []\n for i in 0..3 { xs.push(i)\n xs.push("a") } }', 'int', 1),
    ('fn main() { print([][0]) }', 'needs a type', 1),
    ('fn main() { var x: [int] = []\n print(pop(x)) }', 'empty list', 101),
    ('fn main() { var x: [int] = [1]\n print(x[1]) }', 'out of bounds', 101),
    ('fn main() { var xs: [int; 1] = [1]\n xs.push(2) }', 'declare it as a list', 1),
    ('fn main() { var xs: [int] = []\n xs.append(2) }', "use 'push'", 1),
    ('fn main() { let xs: [int] = []\n xs.push(2) }', 'cannot change', 1),
    ('fn main() { print(geo.area(1)) }', 'add import "geo"', 1),
    ('fn main() { let xs = [x for x in 0..3] }', 'no list comprehensions', 1),
    ('fn main() { print("abc".substring(0, 1)) }', 'take a slice', 1),
    ('fn main() { let d = dict() }', 'var m: {str: int}', 1),
    ('fn main() { let f = lambda x: x }', "no 'lambda'", 1),
    ('fn main() { def f(): pass }', "starts with 'fn'", 1),
    ('fn main() {\n if true {\n  print(1)\n }\n', "t.og:1: error: this '{' is never closed", 1),
    ('fn main() { let x = 5\nif 0 < x < 10 { } }', 'cannot be chained', 1),
    ('fn main() { print("-" * 10) }', 'cannot be multiplied', 1),
    ('fn main() { var g = [[1]]; print(filter(g, fn(r: [int]) -> bool { return true })) }', 'filter() copies the items it keeps', 1),
    ('fn main() { print(map([1], fn(x: str) -> int { return 1 })) }', "'f' of 'map'", 1),
    ('fn main() { var x: List[int] = [] }', "use '[int]'", 1),
    ('fn main() { let xs = [1, 2, 3]\nlet i = 0 - 1\nprint(xs[i]) }', 'index -1, length 3 (line 3)', 101),
    ('fn main() { let s = "abc"\nprint(s[2..9]) }', '[2..9], length 3', 101),
    ('fn main() { var m: {str: int} = {}\nprint(m["zed"]) }', 'missing key "zed"', 101),
    ('fn main() { var m: {int: int} = {}\nm[7] += 1 }', 'missing key 7 ', 101),
    ('fn a() { nope() }\nfn b() { let x: int = "s" }\nfn main() {}', "unknown function 'nope'", 1),
    ('fn a() { nope() }\nfn b() { let x: int = "s" }\nfn main() {}', "t.og:2: error: 'x': expected int, got str", 1),
    ('fn a() { nope() }\nfn b() { let x: int = "s" }\nfn main() {}', "2 errors", 1),
    ('fn a() { nope1()\nnope2() }\nfn main() {' + ' nope3() }', "2 errors", 1),
    (''.join(f'fn f{i}() {{ nope() }}\n' for i in range(12)) + 'fn main() {}', "10 errors (stopped there)", 1),
    ('fn f() -> int { 5 }\nfn main() {}', "to return it, write 'return' before it", 1),
    ('fn g() -> int { return 1 }\nfn f() -> int { g() }\nfn main() {}', "to return the last value, write 'return'", 1),
    ('fn main() { for (var i = 0; i < 3; i += 1) { } }', "write  for i in 0..n", 1),
    ('class A { }\nfn main() {}', "there are no classes", 1),
    ('fn main() {\n    var q: [(int, int)] = []\n}', "there are no tuple types", 1),
    ('enum Option[T] { Some(T), None }\nfn main() { let x = None }', 'cannot tell which Option', 1),
    ('enum Option[T] { Some(T), None }\nfn main() { let x: Option = None }', 'takes 1 type', 1),
    ('enum Option[T] { Some(T), None }\nfn main() { let x: Option[int] = Some("a") }', 'expected int, got str', 1),
    ('enum Option[T] { Some(T), None }\nfn main() { let x = Some(1)\n match x { Some(v) { } } }', 'match is missing None', 1),
    ('enum Option[T] { Some(T), None }\nfn main() { let x = Some(1)\n let y: Option[str] = x }', 'expected Option[str], got Option[int]', 1),
    ('fn main() { print(int("12a")) }', 'not a number: "12a"', 101),
    ('fn main() { print(int("' + 'é' * 40 + '")) }', 'é' * 30 + '"...', 101),
    ('fn app(f: fn()) { f() }\nfn main() { var n = 0\napp(fn() { n += 1 }) }', 'read-only inside', 1),
    ('fn app(f: fn()) { f() }\nfn main() { var xs = [1]\nxs.push(2)\napp(fn() { xs.push(3) }) }', 'read-only inside', 1),
    ('fn app(var s: str, f: fn()) { s = "x"\nf() }\nfn main() { var s = "a"\napp(s, fn() { print(s) }) }', 'cannot also', 1),
    ('fn app(f: fn() -> [int]) {}\nfn main() { var xs = [1]\nxs.push(2)\napp(fn() -> [int] { return xs }) }', 'return copy(xs)', 1),
    ('struct N { xs: [int], n: int }\nfn app(f: fn() -> int) -> int { return f() }\nfn g() -> N { var xs = [1]\nxs.push(2)\nreturn N(xs, app(fn() -> int { return len(xs) })) }\nfn main() {}', 'cannot be copied', 1),
    ('fn app(f: fn(int) -> int) -> bool { return f == f }\nfn main() {}', 'functions cannot be compared', 1),
    ('enum C { Red }\nfn main() { print(C.Rde) }', "enum C has no variant 'Rde'", 1),
    ('enum C { Red }\nfn main() { print(C::Red) }', "write  C.Name", 1),
    ('enum C { Red }\nfn main() { match Red { Red => { } } }', 'right after the pattern', 1),
    ('enum C { Red }\nfn main() { match Red { _ { } } }', 'write  else', 1),
    ('fn main() { var s = "a"\ns.clear() }', 'needs a list, map or set', 1),
    ('fn main() { var m = {"a": 1}\nm.remove("a") }', 'use del(m, key)', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { return H(g) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(var h: H, g: fn(int) -> int) { h.op = g }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn main() { let h = H(fn(x: int) -> int { return x }) }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn main() { print(H(id_) == H(id_)) }', 'cannot compare', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn use_(h: H) -> int { let g = h.op\nreturn g(1) }\nfn main() { let h = H(id_)\nvar t = 0\nparallel for i in 0..9 sum t { t += use_(h) } }', 'not allowed inside a parallel loop', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn use_(h: H) -> int { return h.op(1) }\nfn main() { let h = H(id_)\nvar t = 0\nparallel for i in 0..9 sum t { t += use_(h) } }', 'not allowed inside a parallel loop', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn op(h: H, x: int) -> int { return 0 }\nfn main() { let h = H(id_)\nprint(h.op(1)) }', 'both a function and a function field', 1),
    ('struct W { sort: fn(int) }\nfn main() { }', 'is a built-in function', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { let a = g\nreturn H(a) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { var v = id_\nv = g\nreturn H(v) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { let s = id_\nvar v = s\nv = g\nreturn H(v) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { let s = id_\nlet a = if true { g } else { s }\nreturn H(a) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { let s = id_\nlet a = match 0 { 0 { g } else { s } }\nreturn H(a) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) -> H { let a, n = g, 1\nreturn H(a) }\nfn main() { }', 'takes the name of one of your functions', 1),
    ('struct H { op: fn(int) -> int }\nfn id_(x: int) -> int { return x }\nfn k(g: fn(int) -> int) { var h = H(id_)\nvar n = 0\nh.op, n = g, 1 }\nfn main() { }', 'takes the name of one of your functions', 1),
]

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
env = {**os.environ, "OXY_CC": os.environ.get("OXY_CC", "gcc -fsanitize=address,undefined")}

def run(src, d, extra={}, stdin=''):
    path = os.path.join(d, "t.og")
    open(path, "w").write(src)
    return subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path], capture_output=True, text=True, env={**env, **extra}, input=stdin)

failed = 0
with tempfile.TemporaryDirectory() as d:
    r = run(GOOD[0], d)
    if (r.returncode, r.stdout) != (0, GOOD[1]): failed += 1; print("FAIL good", r.returncode, r.stdout, r.stderr[:1500])
    r = run(STRINGS[0], d, {"OXY_HEAP_STRINGS": "1"})
    if (r.returncode, r.stdout) != (0, STRINGS[1]): failed += 1; print("FAIL strings", r.returncode, r.stdout, r.stderr[:1500])
    r = run(JOIN[0], d, {"OMP_NUM_THREADS": "4"})
    if (r.returncode, r.stdout) != (0, JOIN[1]): failed += 1; print("FAIL join", r.returncode, r.stdout, r.stderr[:1500])
    for extra in ({}, {"OXY_HEAP_STRINGS": "1"}):
        r = run(ENUMS[0], d, extra)
        if (r.returncode, r.stdout) != (0, ENUMS[1]): failed += 1; print("FAIL enums", r.returncode, r.stdout, r.stderr[:1500])
    for extra in ({}, {"OXY_HEAP_STRINGS": "1"}):
        r = run(OWNING[0], d, extra)
        if (r.returncode, r.stdout) != (0, OWNING[1]): failed += 1; print("FAIL owning", r.returncode, r.stdout, r.stderr[:1500])
    for extra in ({}, {"OXY_HEAP_STRINGS": "1"}):
        r = run(BORROW[0], d, extra)
        if (r.returncode, r.stdout) != (0, BORROW[1]): failed += 1; print("FAIL borrow", r.returncode, r.stdout, r.stderr[:1500])
    for extra in ({}, {"OXY_HEAP_STRINGS": "1"}):
        r = run(MOVES[0], d, extra)
        if (r.returncode, r.stdout) != (0, MOVES[1]): failed += 1; print("FAIL moves", r.returncode, r.stdout, r.stderr[:1500])
    for extra in ({}, {"OXY_HEAP_STRINGS": "1"}):
        r = run(PARTS[0], d, extra)
        if (r.returncode, r.stdout) != (0, PARTS[1]): failed += 1; print("FAIL parts", r.returncode, r.stdout, r.stderr[:1500])
    moved = open(os.path.join(root, "tests", "cases", "move_last_use.og")).read()
    r = run(moved, d)   # under the sanitizers: a moved list is freed once
    if (r.returncode, r.stdout) != (0, '[[0], [1], [2]] [Bag([1, 2, 3, 4])] 15 [{"a": 1}] 9\n'): failed += 1; print("FAIL move on last use", r.returncode, r.stdout, r.stderr[:1500])
    owned = '''struct P { name: str, tags: [str] }
fn main() {
    var m: {int: P} = {}
    for i in 0..3 { m[i] = P(f"p{i}", ["a"]) }
    del(m, 1)
    var vs = values(m)
    for var v in vs { v.tags.push(v.name) }
    print(vs)
    print(values(m))
    var l: {str: [int]} = {"x": [1]}
    var ls = values(l)
    ls[0].push(2)
    print(ls, l)
}
'''
    r = run(owned, d)   # under the sanitizers: values() gives its own copies
    if (r.returncode, r.stdout) != (0, '[P("p0", ["a", "p0"]), P("p2", ["a", "p2"])]\n[P("p0", ["a"]), P("p2", ["a"])]\n[[1, 2]] {"x": [1]}\n'): failed += 1; print("FAIL values of lists", r.returncode, r.stdout, r.stderr[:1500])
    data = os.path.join(d, "data.txt")
    open(data, "w").write("x" * 5000)
    src = '''fn main() {
    var total = 0
    while not eof() {
        let line = input()
        if len(line) == 0 { print("empty")
            continue }
        total += int(line)
    }
    print(total)
    print(len(input()))
    print(len(read_file("%s")))
    print(int("-9223372036854775808"))
    print(int("9223372036854775807"))
}
''' % data.replace("\\", "/")
    r = run(src, d, stdin="5\r\n\n-2\n" + "0" * 200 + "7\n40")
    want = "empty\n50\n0\n5000\n-9223372036854775808\n9223372036854775807\n"
    if (r.returncode, r.stdout) != (0, want): failed += 1; print("FAIL input", r.returncode, r.stdout, r.stderr[:1500])
    for text, message in [("", "not a number"), ("-", "not a number"), ("1x", "not a number"), (" 1", "not a number"),
                          ("9223372036854775808", "does not fit"), ("-9223372036854775809", "does not fit")]:
        r = run('fn main() { print(int("%s")) }' % text, d)
        if r.returncode != 101 or message not in r.stderr: failed += 1; print("FAIL int", repr(text), r.returncode, r.stderr[:500])
    r = run('fn main() { print(read_file("no/such/file")) }', d)
    if r.returncode != 101 or "cannot open file" not in r.stderr: failed += 1; print("FAIL read_file", r.returncode, r.stderr[:500])
    path = os.path.join(d, "a.og")
    open(path, "w").write('''fn main() {
    let a = args()
    print(len(a))
    for i in 0..len(a) { print(a[i] + "|") }
    print(len(args()))
}
''')
    for given, passed in [([], []), (["x", "two words", "", "-o", "--native"], ["x", "two words", "", "-o", "--native"]),
                          (["--", "--native"], ["--native"]), (["--native", "y"], ["y"])]:
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path, *given], capture_output=True, text=True, env=env)
        want = f"{len(passed)}\n" + "".join(p + "|\n" for p in passed) + f"{len(passed)}\n"
        if (r.returncode, r.stdout) != (0, want): failed += 1; print("FAIL args", given, r.returncode, r.stdout, r.stderr[:800])
    for src, message, code in BAD:
        r = run(src, d)
        if r.returncode != code or message not in re.sub(r'(\.og:\d+):\d+:', r'\1:', r.stderr): failed += 1; print("FAIL", message, r.returncode, r.stderr[:500])
print(f"{len(BAD) + 26 - failed} of {len(BAD) + 26} language tests passed")
sys.exit(bool(failed))
