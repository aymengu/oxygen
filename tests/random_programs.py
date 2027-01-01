#!/usr/bin/env python3
"""Writes random valid programs twice, in Oxygen and in Python, and checks that the compiled Oxygen prints the
same as Python. Programs are built with AddressSanitizer and UndefinedBehaviorSanitizer, and with every string
counted, so a wrong free, a leak or undefined behaviour fails too. Needs gcc.

    python tests/random_programs.py              # seeds 0 to 59
    python tests/random_programs.py 500 1000     # 500 programs starting at seed 1000
"""
import os, random, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

# Every int is kept small with wrap(), so no program overflows. Ints divide toward zero, unlike Python's //.
OG_HEAD = '''struct Item { name: str, n: int, tags: [str] }
struct Point { x: int, y: int }
struct Box { points: [Point], label: str }
fn both(x: int, y: str) -> (str, int) { return y, x }
fn pick_first[T](a: T, b: T, first: bool) -> T { return if first { a } else { b } }
fn small(x: int) -> Option[int] { if x < 50 { return Some(x) }; return None }
fn halve(x: int) -> Option[int] { let v = try small(x); return Some(v / 2) }
fn make(n: int, w: str) -> Box { var ps: [Point] = []; for i in 0..n { ps.push(Point(i, n)) }; return Box(ps, w + str(n)) }
enum Value { Num(int), Text(str), Many([int]), Nothing }
fn wrap(x: int) -> int { return x % 10007 }
fn total(xs: [int]) -> int { var t = 0; for x in xs { t = wrap(t + x) }; return t }
fn twice(var xs: [int]) { let old = len(xs); for i in 0..old { if len(xs) < 40 { xs.push(wrap(xs[i] * 2)) } } }
fn show(v: Value) -> str {
    return match v {
        Num(n) { f"num {n}" }
        Text(s) { "text " + s }
        Many(xs) { f"many {total(xs)} {len(xs)}" }
        Nothing { "nothing" }
    }
}
'''
PY_HEAD = '''class Item:
    def __init__(self, name, n, tags): self.name, self.n, self.tags = name, n, tags
def wrap(x): return x % 10007 if x >= 0 else -(-x % 10007)
def total(xs):
    t = 0
    for x in xs: t = wrap(t + x)
    return t
def twice(xs):
    for i in range(len(xs)):
        if len(xs) < 40: xs.append(wrap(xs[i] * 2))
def show(v):
    kind, x = v
    if kind == "Num": return f"num {x}"
    if kind == "Text": return "text " + x
    if kind == "Many": return f"many {total(x)} {len(x)}"
    return "nothing"
def cut(s, n): return s[:n]
class Point:
    def __init__(self, x, y): self.x, self.y = x, y
class Box:
    def __init__(self, points, label): self.points, self.label = points, label
def both(x, y): return y, x
def pick_first(a, b, first): return a if first else b
def small(x): return x if x < 50 else None
def halve(x):
    v = small(x)
    return None if v is None else int(v / 2)
def make(n, w): return Box([Point(i, n) for i in range(n)], w + str(n))
'''

class Program:
    """Each method returns a pair: the Oxygen text and the Python text with the same meaning."""
    def __init__(s, seed):
        s.r = random.Random(seed)

    def both(s, text): return text, text

    def word(s): return s.both('"' + s.r.choice(['', 'a', 'bc', 'def', 'oxygen', 'x y']) + '"')

    def num(s, depth=0):
        r = s.r
        leaf = [lambda: s.both(str(r.randrange(-20, 100))), lambda: s.both(r.choice(['a', 'b', 'c']))]
        if depth > 2: return r.choice(leaf)()
        def math():
            (a, x), (b, y) = s.num(depth + 1), s.num(depth + 1)
            op = r.choice('+-*')
            return f"wrap({a} {op} {b})", f"wrap({x} {op} {y})"
        def length():
            a, x = r.choice([s.text(depth + 1), s.both('xs'), s.both('items'), s.both('m')])
            return f"len({a})", f"len({x})"
        def item(): return "xs[abs(a) % len(xs)]", "xs[abs(a) % len(xs)]"
        def choice():
            (c, z), (a, x), (b, y) = s.cond(depth + 1), s.num(depth + 1), s.num(depth + 1)
            return f"if {c} {{ {a} }} else {{ {b} }}", f"({x} if {z} else {y})"
        def pick():
            (a, x), (b, y), (c, z) = s.num(depth + 1), s.num(depth + 1), s.num(depth + 1)
            return (f"match abs({a}) % 3 {{ 0 {{ {b} }} 1 {{ {c} }} else {{ 7 }} }}",
                    f"({y} if abs({x}) % 3 == 0 else {z} if abs({x}) % 3 == 1 else 7)")
        def get():
            a, x = s.text(depth + 1)
            return f"get(m, {a}, -1)", f"m.get({x}, -1)"
        def added(): return "total(xs + [a, b])", "total(xs + [a, b])"
        def filtered():
            a, x = s.num(depth + 1)
            return (f"total(xs.filter(fn(v: int) -> bool {{ return v > {a} }}))",
                    f"total([v for v in xs if v > {x}])")
        return r.choice(leaf * 2 + [math, math, length, item, choice, pick, get, added, filtered])()

    def cond(s, depth=0):
        r = s.r
        def compare():
            (a, x), (b, y) = s.num(depth + 1), s.num(depth + 1)
            op = r.choice(['<', '<=', '==', '!=', '>', '>='])
            return f"{a} {op} {b}", f"{x} {op} {y}"
        def texts():
            (a, x), (b, y) = s.text(depth + 1), s.text(depth + 1)
            op = r.choice(['==', '!=', '<', 'in'])
            return f"{a} {op} {b}", f"{x} {op} {y}"
        def joined():
            (a, x), (b, y) = compare(), texts()
            op = r.choice(['and', 'or'])
            return f"({a}) {op} ({b})", f"({x}) {op} ({y})"
        return r.choice([compare, texts, joined] if depth < 2 else [compare])()

    def text(s, depth=0):
        r = s.r
        leaf = [s.word, lambda: s.both(r.choice(['s', 't']))]
        if depth > 2: return r.choice(leaf)()
        def join():
            (a, x), (b, y) = s.text(depth + 1), s.text(depth + 1)
            return f"cut({a} + {b}, 30)", f"cut({x} + {y}, 30)"
        def number():
            a, x = s.num(depth + 1)
            return f"str({a})", f"str({x})"
        def field(): return ("items[abs(a) % len(items)].name",) * 2
        def shown(): return "show(vs[abs(b) % len(vs)])", "show(vs[abs(b) % len(vs)])"
        def upper():
            a, x = s.text(depth + 1)
            return f"{a}.upper()", f"{x}.upper()"
        def choice():
            (c, z), (a, x), (b, y) = s.cond(depth + 1), s.text(depth + 1), s.text(depth + 1)
            return f"if {c} {{ {a} }} else {{ {b} }}", f"({x} if {z} else {y})"
        def pick():
            (a, x), (b, y), (c, z) = s.text(depth + 1), s.text(depth + 1), s.text(depth + 1)
            return (f'match {a} {{ "a", "bc" {{ {b} }} else {{ {c} }} }}',
                    f'({y} if {x} in ("a", "bc") else {z})')
        return r.choice(leaf * 2 + [join, number, field, shown, upper, choice, pick])()

    def value(s):
        r = s.r
        k = r.randrange(4)
        if k == 0: a, x = s.num(); return f"Num({a})", f'("Num", {x})'
        if k == 1: a, x = s.text(); return f"Text({a})", f'("Text", {x})'
        if k == 2: return "Many(copy(xs))", '("Many", list(xs))'
        return "Nothing", '("Nothing", None)'

    def statement(s, depth=0):
        """A list of (indent, Oxygen line, Python line). An empty line in one language stands for nothing there."""
        r = s.r
        def one(a, x): return [(0, a, x)]
        def block(): return [(i + 1, a, x) for _ in range(r.randrange(1, 4)) for i, a, x in s.statement(depth + 1)]
        def set_int():
            v = r.choice('abc'); a, x = s.num()
            return one(f"{v} = {a}", f"{v} = {x}")
        def set_str():
            v = r.choice('st'); a, x = s.text()
            return one(f"{v} = {a}", f"{v} = {x}")
        def push():
            a, x = s.num()
            return one(f"if len(xs) < 40 {{ xs.push({a}) }}", f"if len(xs) < 40: xs.append({x})")
        def pop(): return one("if len(xs) > 1 { a = xs.pop() }", "if len(xs) > 1: a = xs.pop()")
        def store():
            a, x = s.num()
            return one(f"xs[abs(b) % len(xs)] = {a}", f"value = {x}; xs[abs(b) % len(xs)] = value")
        def whole():
            return r.choice([one("sort(xs)", "xs.sort()"), one("reverse(xs)", "xs.reverse()"), one("twice(xs)", "twice(xs)"),
                             one("if len(xs) > 2 { xs = xs[1..len(xs)] }", "if len(xs) > 2: xs = xs[1:]"),
                             one("if len(xs) < 20 { xs += [c, a] }", "if len(xs) < 20: xs += [c, a]")])
        def item():
            (a, x), (b, y) = s.text(), s.num()
            return one(f"if len(items) < 8 {{ items.push(Item({a}, {b}, [s])) }}",
                       f"if len(items) < 8: items.append(Item({x}, {y}, [s]))")
        def change_item():
            a, x = s.text()
            return one(f"items[abs(a) % len(items)].name = {a}", f"value = {x}; items[abs(a) % len(items)].name = value") + \
                   one(f"if len(items[0].tags) < 5 {{ items[0].tags.push(t) }}", "if len(items[0].tags) < 5: items[0].tags.append(t)")
        def put():
            (a, x), (b, y) = s.text(), s.num()
            return one(f"m[{a}] = {b}", f"value = {y}; m[{x}] = value")
        def delete():
            a, x = s.text()
            return one(f"del(m, {a})", f"m.pop({x}, None)")
        def new_value():
            a, x = s.value()
            return one(f"if len(vs) < 8 {{ vs.push({a}) }} else {{ vs[abs(c) % len(vs)] = {a} }}",
                       f"if len(vs) < 8: vs.append({x})\nelse: vs[abs(c) % len(vs)] = {x}")
        def branch():
            c, z = s.cond()
            return [(0, f"if {c} {{", f"if {z}:")] + block() + [(0, "} else {", "else:")] + block() + [(0, "}", "")]
        def loop():
            i = f"i{depth}"
            return [(0, f"for {i} in 0..{r.randrange(1, 5)} {{", None)] + block() + [(0, "}", "")]
        def each():
            head = r.choice([(f"for e{depth} in vs {{", f"for e{depth} in list(vs):", f"print(show(e{depth}))", f"print(show(e{depth}))"),
                             (f"for k{depth}, v{depth} in m {{", f"for k{depth}, v{depth} in list(m.items()):", f"a = wrap(a + v{depth} + len(k{depth}))", f"a = wrap(a + v{depth} + len(k{depth}))")])
            return [(0, head[0], head[1]), (1, head[2], head[3]), (0, "}", "")]
        def show():
            (a, x), (b, y) = s.num(), s.text()
            return one(f'print(f"{{{a}}} {{t}}", {b})', f'n = {x}; print(f"{{n}} {{t}}", {y})')
        def append_str():
            a, x = s.text()
            return one(f"if len(s) < 40 {{ s += {a} }}", f"if len(s) < 40: s += {x}")
        def several():
            (a, x), (b, y) = s.num(), s.text()
            return one(f"t, a = both({a}, {b})", f"t, a = both({x}, {y})")
        def swap():
            return r.choice([one("s, t = t, s", "s, t = t, s"), one("a, b, c = c, a, b", "a, b, c = c, a, b"),
                             one("xs[0], xs[len(xs) - 1] = xs[len(xs) - 1], xs[0]", "xs[0], xs[len(xs) - 1] = xs[len(xs) - 1], xs[0]")])
        def generic():
            (a, x), (b, y), (c, z) = s.text(), s.text(), s.cond()
            return one(f"t = pick_first({a}, {b}, {c})", f"t = pick_first({x}, {y}, {z})")
        def option():
            a, x = s.num()
            return one(f"match halve({a}) {{ Some(h) {{ b = h }} None {{ c = wrap(c + 1) }} }}",
                       f"h = halve({x})\nif h is not None: b = h\nelse: c = wrap(c + 1)")
        def chars():
            a, x = s.text()
            return one(f"for ch in {a} {{ if len(t) < 40 {{ t = ch + t }} }}", f"for ch in {x}:\n    if len(t) < 40: t = ch + t")
        def split():
            a, x = s.text()
            return one(f'for part in split({a}, " ") {{ a = wrap(a * 3 + len(part)) }}',
                       f'for part in ({x}).split(" "): a = wrap(a * 3 + len(part))')
        def boxes():
            (a, x), (b, y) = s.num(), s.text()
            return one(f"if len(boxes) < 6 {{ boxes.push(make(abs({a}) % 4, {b})) }}",
                       f"if len(boxes) < 6: boxes.append(make(abs({x}) % 4, {y}))")
        def point():
            a, x = s.num()
            return one(f"if len(boxes) > 0 {{ let k = abs(a) % len(boxes); if len(boxes[k].points) > 0 {{ var p = boxes[k].points[0]; p.x = {a}; boxes[k].points[0].y = p.x; b = p.y; boxes[k].points.push(p) }} }}", None) if False else \
                   one(f"if len(boxes) > 0 {{ if len(boxes[0].points) > 0 {{ var p = boxes[0].points[0]; p.x = {a}; boxes[0].points[0].y = p.x; b = p.y; if len(boxes[0].points) < 6 {{ boxes[0].points.push(p) }} }} }}",
                       f"if len(boxes) > 0 and len(boxes[0].points) > 0:\n    p = Point(boxes[0].points[0].x, boxes[0].points[0].y); p.x = {x}; boxes[0].points[0].y = p.x; b = p.y\n    if len(boxes[0].points) < 6: boxes[0].points.append(p)")
        def drop():
            return one("if len(boxes) > 0 { let old = boxes.pop(); t = old.label }", "if len(boxes) > 0: t = boxes.pop().label")
        def groups():
            (a, x), (b, y) = s.text(), s.num()
            return one(f"if {a} not in g {{ g[{a}] = [] }}", f"g.setdefault({x}, [])") + \
                   one(f"for k in g {{ if len(g[k]) < 5 {{ g[k].push({b}) }} }}", f"for k in g:\n    if len(g[k]) < 5: g[k].append({y})")
        def seen_add():
            a, x = s.text()
            return one(f"if {a} in seen {{ del(seen, {a}) }} else {{ seen.add({a}) }}",
                       f"k = {x}\nif k in seen: del seen[k]\nelse: seen[k] = True")
        def captured():
            return one("b = wrap(total(xs.map(fn(v: int) -> int { return wrap(v + len(items) + len(s) + total(xs)) })))",
                       "b = wrap(total([wrap(v + len(items) + len(s) + total(xs)) for v in xs]))")
        kinds = [append_str, several, swap, generic, option, chars, split, boxes, point, drop, groups, seen_add, captured,
                 set_int, set_str, set_str, push, pop, store, whole, item, change_item, put, delete, new_value, show]
        if depth < 2: kinds += [branch, loop, each]
        return r.choice(kinds)()

    def write(s):
        og = ['fn cut(s: str, n: int) -> str { return if len(s) > n { s[0..n] } else { s } }', 'fn main() {']
        py = []
        for name, value in (('a', '3'), ('b', '5'), ('c', '-7'), ('s', '"ox"'), ('t', '""')):
            og.append(f"var {name} = {value}"); py.append(f"{name} = {value}")
        og += ['var xs: [int] = [4, 1, 9]', 'var items = [Item("first", 1, ["z"])]', 'var vs = [Num(1), Text("hi" + s), Nothing]',
               'var m: {str: int} = {"a": 1}',
               'var boxes: [Box] = []', 'var g: {str: [int]} = {}', 'var seen: {str} = {}']
        py += ['xs = [4, 1, 9]', 'items = [Item("first", 1, ["z"])]', 'vs = [("Num", 1), ("Text", "hi" + s), ("Nothing", None)]',
               'm = {"a": 1}', 'boxes = []', 'g = {}', 'seen = {}']
        for _ in range(s.r.randrange(8, 30)):
            for indent, a, x in s.statement():
                og.append(a)
                if x is None: x = f"for {a.split()[1]} in range({a.split()[3].split('..')[1]}):"
                py += ['    ' * indent + row for row in x.split('\n') if row]
        end = ('print(a, b, c, s, t, total(xs), len(xs))', 'for v in vs { print(show(v)) }',
               'for it in items { print(it.name, it.n, it.tags.join(",")) }', 'for k, v in m { print(k, v) }',
               'for bx in boxes { write(f"{bx.label} {len(bx.points)}"); for p in bx.points { write(f" {p.x} {p.y}") }; print() }',
               'for k, v in g { print(k, total(v), len(v)) }', 'for k in seen { print(k) }')
        og += [*end, '}']
        py += ['print(a, b, c, s, t, total(xs), len(xs))', 'for v in vs: print(show(v))',
               'for it in items: print(it.name, it.n, ",".join(it.tags))', 'for k, v in m.items(): print(k, v)',
               'for bx in boxes: print(f"{bx.label} {len(bx.points)}" + "".join(f" {p.x} {p.y}" for p in bx.points))',
               'for k, v in g.items(): print(k, total(v), len(v))', 'for k in seen: print(k)']
        return OG_HEAD + '\n'.join(og) + '\n', PY_HEAD + '\n'.join(py) + '\n'

def run(command, **options):
    return subprocess.run(command, capture_output=True, text=True, timeout=120, **options)

def check(seed, folder):
    """None when both agree, else what went wrong."""
    og, py = Program(seed).write()
    source, script, c, exe = (os.path.join(folder, f"p.{e}") for e in ('og', 'py', 'c', 'exe'))
    for path, text in ((source, og), (script, py)):
        with open(path, 'w') as f: f.write(text)
    want = run([sys.executable, script])
    if want.returncode: return "the Python version failed (a bug in this test)\n" + want.stderr
    made = run([sys.executable, os.path.join(root, "oxy"), "c", source], env={**os.environ, "OXY_HEAP_STRINGS": "1"})
    if made.returncode: return "oxy failed\n" + made.stderr
    with open(c, 'w') as f: f.write(made.stdout)
    built = run(["gcc", "-O1", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fopenmp", c, "-o", exe, "-lm"])
    if built.returncode: return "gcc failed\n" + built.stderr[:3000]
    got = run([exe])
    if got.returncode: return f"the program failed ({got.returncode})\n" + got.stderr[:3000]
    if got.stdout != want.stdout:
        rows = zip(got.stdout.splitlines() + [''], want.stdout.splitlines() + [''])
        return "different output\n" + next((f"Oxygen {a!r}\nPython {b!r}" for a, b in rows if a != b), '')

def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    first = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    failed = 0
    with tempfile.TemporaryDirectory() as folder:
        for seed in range(first, first + count):
            problem = check(seed, folder)
            if problem:
                print(f"FAIL seed {seed}: {problem}", flush=True); failed += 1
                if failed >= 5: break
    print(f"{count} random programs, {failed} failed")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()
