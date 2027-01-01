#!/usr/bin/env python3
"""Checks 'oxy test' and env()."""
import os, shutil, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
env = {**os.environ, "OXY_DEMO": "hi there"}
env.pop("OXY_UNSET", None)
failed = 0

def check(name, cmd, src, code, *parts, without=None):
    global failed
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "t.og")
        with open(path, "w") as f: f.write(src)
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), cmd, path], capture_output=True, text=True, env=env)
    out = r.stdout + r.stderr
    ok = r.returncode == code and all(p in out for p in parts) and not (without and without in out)
    print("PASS" if ok else "FAIL", name)
    if not ok: print(out); failed += 1

check("passing tests, no main", "test", "fn test_a() { assert(true) }\nfn test_b() { print(\"in b\") }\n", 0, "ok   test_a", "in b\nok   test_b", "2 passed, 0 failed")
check("a failure does not stop the rest", "test", "fn test_a() { assert(1 > 2, \"bad\") }\nfn test_b() {}\nfn main() { print(\"MAIN\") }\n", 1, "FAIL test_a", "assertion failed: bad", "ok   test_b", "1 passed, 1 failed")
check("no tests", "test", "fn main() {}\n", 1, "no tests found")
check("test with a parameter", "test", "fn test_a(x: int) {}\n", 1, "takes nothing and returns nothing")
check("run still needs main", "run", "fn test_a() {}\n", 1, "missing fn main()")
check("check takes a module without main", "check", "fn f() -> int { return 1 }\n", 0, "ok")
check("a module's type errors are shown", "check", "fn f() -> int { return true }\n", 1, "return: expected int, got bool")
check("check still rejects a bad main", "check", "fn main(x: int) {}\n", 1, "main takes nothing")
check("hint for items()", "check", "fn main() { let m = {1: 2}; for k in m.items() {} }\n", 1, "for key, value in m")
check("hint for isEmpty()", "check", "fn main() { let s = \"\"; print(s.isEmpty()) }\n", 1, "len(x) == 0")
check("hint for to_int()", "check", "fn main() { print(\"1\".to_int()) }\n", 1, "use 'int'")
check("hint for format()", "check", "fn main() { print(format(1)) }\n", 1, "f-string")
check("an own function with such a name wins", "run", "fn format(x: int) -> int { return x }\nfn main() { print(format(3)) }\n", 0, "3")
check("anonymous function without types", "run", "fn main() { let n = 2; print([1, 2, 3].filter(fn(x) { return x >= n }).map(fn(x) { return f\"#{x}\" })) }\n", 0, "[\"#2\", \"#3\"]")
check("sort_by with an untyped key", "run", "struct P { a: int }\nfn main() { var ps = [P(2), P(1)]; ps.sort_by(fn(p) { return p.a }); print(ps) }\n", 0, "[P(1), P(2)]")
check("generic call cannot type a parameter", "check", "fn f[T](g: fn(T) -> int) -> int { return 0 }\nfn main() { print(f(fn(x) { return 1 })) }\n", 1, "cannot tell the type of 'x'")
check("untyped function with the wrong count", "check", "fn main() { print([1].map(fn(x, y) { return x })) }\n", 1, "takes 1 value, not 2")
check("empty map typed by its use", "run", "fn main() { var m = {}\n for w in \"a b a\".split(\" \") { m[w] = m.get(w, 0) + 1 }\n print(m) }\n", 0, "{\"a\": 2, \"b\": 1}")
check("empty set typed by add", "run", "fn main() { var s = {}; for c in \"aab\" { s.add(c) }; print(s) }\n", 0, "{\"a\", \"b\"}")
check("empty map with no use", "check", "fn main() { var m = {}; print(m) }\n", 1, "only starts a new map with a type")
check("no C compiler warnings on the screen", "run", "fn main() { let a: Option[int] = None; print(a == a) }\n", 0, "true")
check("hint for storing a sort", "check", "fn main() { let a = [2, 1]; var b = [1]; b.push(2); let c = b.sort(); print(a, c) }\n", 1, "write sorted(xs)")
check("negative index hint", "check", "fn main() { let xs = [1]; print(xs[-1]) }\n", 1, "len(xs) - 1")
check("built-ins passed as functions", "run", "fn main() { print(\"1 2\".split(\" \").map(int), [\"a\"].map(upper), [1, 2].map(str), [\"1\", \"x\"].filter(is_int)) }\n", 0, "[1, 2] [\"A\"] [\"1\", \"2\"] [\"1\"]")
check("sort_by a built-in", "run", "fn main() { var w = [\"ccc\", \"a\"]; w.sort_by(len); print(w) }\n", 0, "[\"a\", \"ccc\"]")
check("grouping into an untyped map", "run", "fn main() { var g = {}\n for w in [\"ab\", \"cd\", \"ae\"] { let k = w[0..1]\n if k not in g { g[k] = [] }\n g[k].push(w) }\n print(g) }\n", 0, "{\"a\": [\"ab\", \"ae\"], \"c\": [\"cd\"]}")
check("untyped map of written lists", "run", "fn main() { var g = {}; g[\"x\"] = [1]; print(g) }\n", 0, "{\"x\": [1]}")
check("hint for a let in for", "check", "fn main() { for let x in [1] {} }\n", 1, "without 'let'")
check("for var needs a variable", "check", "fn main() { for var x in [1] {} }\n", 1, "changes the items of a variable")
check("several variants need no brackets", "check", "enum E { A(int), B }\nfn main() { match B { A, B {} } }\nfn f(e: E) { match e { A(x), B {} } }\n", 1, "lists only their names")
check("or between variants", "check", "enum E { A, B }\nfn main() { match B { A or B {} } }\n", 1, "with commas")
check("hint for sep=", "check", "fn main() { print(1, sep=\"\") }\n", 1, "use write()")
check("hint for splitting a list into names", "check", "fn main() { let a, b = \"x y\".split(\" \") }\n", 1, "parts[0]")
check("hint for reversing a str", "check", "fn main() { let s = \"ab\"; print(s.reverse()) }\n", 1, "reversed(chars(s))")
check("hint for enumerate", "check", "fn main() { for i, x in enumerate([1]) {} }\n", 1, "for i, x in xs")
check("hint for contains_key", "check", "fn main() { let m = {1: 2}; print(m.contains_key(1)) }\n", 1, "contains() or has()")
check("env", "run", "fn main() { print(env(\"OXY_DEMO\") + \"|\" + env(\"OXY_UNSET\") + \"|\") }\n", 0, "hi there||")
check("env kept in a list", "run", "fn main() { var xs: [str] = []; for i in 0..3 { xs.push(env(\"OXY_DEMO\")) }; print(xs) }\n", 0, "[\"hi there\", \"hi there\", \"hi there\"]")
check("env name from a slice", "run", "fn main() { let s = \"OXY_DEMOxx\"; print(env(s[0..8])) }\n", 0, "hi there")
check("env needs a str", "check", "fn main() { print(env(1)) }\n", 1, "'env' takes 1 str")
check("own env wins", "run", "fn env(x: int) -> int { return x }\nfn main() { print(env(7)) }\n", 0, "7")
check("column and caret", "check", "fn main() {\n    print(1 + nope)\n}\n", 1, "t.og:2:15: error: unknown variable 'nope'", "    print(1 + nope)\n              ^")
check("type error points at the value", "check", "fn main() {\n    let x: int = \"s\"\n}\n", 1, "t.og:2:18: error:", "\n                 ^")
check("column inside an f-string", "check", "fn main() {\n    print(f\"v={zz}\")\n}\n", 1, "t.og:2:11: error:")
import runpy
sys.path.insert(0, root)
oxy = runpy.run_path(os.path.join(root, "oxyc.py"), run_name="oxyc")
MESSY = 'fn main() {   \n  let xs = [1,\n2]\n      let y = 1 +\n2\n\tif y > 0 {\n// note\n  /* a {\n     b */\nfoo([\n1\n])\n } else {\n print("}{")\n }\n}\n\n\n'
NEAT = 'fn main() {\n    let xs = [1,\n        2]\n    let y = 1 +\n        2\n    if y > 0 {\n        // note\n        /* a {\n     b */\n        foo([\n            1\n        ])\n    } else {\n        print("}{")\n    }\n}\n'
got = oxy["indent_source"](MESSY)
ok = got == NEAT and oxy["indent_source"](NEAT) == NEAT
print("PASS" if ok else "FAIL", "fmt indents")
if not ok: print(got); failed += 1
check("fmt rewrites", "fmt", "fn main() {\nprint(1)\n}\n", 0, "formatted")
check("fmt leaves a neat file alone", "fmt", "fn main() {\n    print(1)\n}\n", 0)
check("fmt refuses unbalanced brackets", "fmt", "fn main() {\n", 1, "is never closed")
if sys.platform.startswith("linux") and shutil.which("gcc"):
    # a 'clang' without OpenMP beside a gcc that has it: parallel loops must still be built with gcc
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "clang"), "w") as f: f.write("#!/bin/sh\nexit 1\n")
        os.chmod(os.path.join(d, "clang"), 0o755)
        old = dict(env)
        env.update(PATH=d + os.pathsep + env["PATH"], OXY_NO_CACHE="1")
        env.pop("OXY_CC", None)
        check("gcc takes over from a clang without OpenMP", "run", "fn main() { var a = 0\n parallel for i in 0..10 sum a { a += i }\n print(a) }\n", 0, "45", without="OpenMP not available")
        env.clear(); env.update(old)
# our options may stand before the file, and what follows it still reaches the program
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "t.og")
    with open(path, "w") as f: f.write("fn main() { print(args()) }\n")
    r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", "--quick", path, "a", "--native"], capture_output=True, text=True, env=env)
    ok = (r.returncode, r.stdout) == (0, '["a", "--native"]\n')
    print("PASS" if ok else "FAIL", "option before the file")
    if not ok: print(r.stdout + r.stderr); failed += 1
check("a misspelled field", "check", "struct P { health: int }\nfn main() { print(P(1).helth) }\n", 1, "did you mean 'health'?")
check("a misspelled variant", "check", "enum E { Fast, Slow }\nfn main() { let e = Fats }\n", 1, "did you mean 'Fast'?")
# --trace prints the calls that led to a panic; without it there is no such list
TRACE = "fn get(i: int) -> int { return [1][i] }\nfn use(i: int) -> int {\n    return get(i)\n}\nfn main() { print(use(5)) }\n"
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "t.og")
    with open(path, "w") as f: f.write(TRACE)
    for flags, want in ((["--trace"], "  in get (line 1)\n  called from use (line 3)\n  called from main (line 5)\n"), ([], "")):
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path, *flags], capture_output=True, text=True, env=env)
        ok = r.returncode == 101 and r.stderr == "panic: index out of bounds: index 5, length 1 (line 1)\n" + want
        print("PASS" if ok else "FAIL", "panic", *flags)
        if not ok: print(r.stdout + r.stderr); failed += 1
sys.exit(1 if failed else 0)
