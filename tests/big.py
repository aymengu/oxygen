#!/usr/bin/env python3
"""Shapes that large or generated programs have: long 'else if' chains, long expressions and long literals."""
import os, shutil, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
chain = "".join(f" else if x == {i} {{ return {i} }}\n" for i in range(1, 2000))
program = f"""fn pick(x: int) -> int {{
    if x == 0 {{ return 0 }}
{chain} else {{ return -1 }}
}}
fn main() {{
    let one = 1
    print(pick(1999), pick(5000))
    print({" + ".join(["one"] * 3000)})
    var whole: [int] = [{", ".join(map(str, range(-10000, 30000)))}]
    var parts: [float] = [{", ".join(["0.5"] * 100)}]
    whole.push(7)
    print(len(whole), sum(whole), sum(parts))
}}
"""
# long tables of constants: strs, structs and map pairs
names = ", ".join(f'"n{i}"' for i in range(3000))
records = ", ".join(f'P({i}, "r{i}", 0.5)' for i in range(3000))
pairs = ", ".join(f'"k{i}": {i}' for i in range(3000))
program = "struct P { id: int, name: str, w: float }\n" + program.rstrip()[:-1] + f"""    var names = [{names}]
    names[0] += "!"
    let records = [{records}]
    let ids = {{{pairs}}}
    print(len(names), names[0], names[2999], records[2999], len(ids), ids["k2999"])
}}
"""
wanted = "1999 -1\n3000\n40001 399980007 50\n3000 n0! n2999 P(2999, \"r2999\", 0.5) 3000 2999\n"
failed = 0
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "big.og")
    with open(path, "w") as f: f.write(program)
    for extra in ([], ["--quick"]):
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path, *extra], capture_output=True, text=True, timeout=240)
        ok = r.returncode == 0 and r.stdout == wanted
        print("PASS" if ok else "FAIL", "big program", *extra)
        if not ok: print(r.stdout[-500:], r.stderr[-500:]); failed += 1
# many untyped [] and [1, 2] in one function: finding their types must not read the whole function once for each
many = "".join(f"    var e{i} = []\n    var a{i} = [1, 2]\n" for i in range(2000))
many += "".join(f"    e{i}.push({i})\n    print(a{i}[0])\n" for i in range(2000))
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "many.og")
    with open(path, "w") as f: f.write("fn main() {\n" + many + "}\n")
    try:   # about 6 s on one core of a cloud VM; over 60 s before
        ok = subprocess.run([sys.executable, os.path.join(root, "oxy"), "check", path], capture_output=True, timeout=45).returncode == 0
    except subprocess.TimeoutExpired: ok = False
    print("PASS" if ok else "FAIL", "many declarations in one function")
    failed += not ok
# enough C that gcc is asked to build it on several cores (-flto): the result and the panics must not change
parts = "".join(f"""struct R{i} {{ tags: [str] }}
fn w{i}(x: int) -> int {{
    var r = R{i}(["a", "b"])
    r.tags.push(f"n{{x}}")
    var t = 0
    for s in r.tags {{ t += len(s) }}
    return t
}}
""" for i in range(300))
calls = "".join(f"    s += w{i}({i})\n" for i in range(300))
crash = "fn deep(n: int) -> int {\n    return deep(n + 1) + 1\n}\n"
wide = parts + crash + "fn main() {\n    var s = 0\n" + calls + "    parallel for i in 0..100 sum s { s += i }\n    print(s)\n    print(deep(0))\n}\n"
total = sum(3 + len(str(i)) for i in range(300)) + 4950
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "wide.og")
    with open(path, "w") as f: f.write(wide)
    r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", path], capture_output=True, text=True, timeout=240)
    ok = r.returncode == 101 and r.stdout == f"{total}\n" and "panic: stack overflow" in r.stderr
    print("PASS" if ok else "FAIL", "program built on several cores")
    if not ok: print(r.returncode, r.stdout[-500:], r.stderr[-500:]); failed += 1
    # with no compiler asked for, a large program goes to gcc even when a clang is installed
    if sys.platform.startswith("linux") and shutil.which("gcc") and (os.cpu_count() or 1) > 1:
        with open(os.path.join(d, "clang"), "w") as f: f.write("#!/bin/sh\necho 'clang was used' >&2\nexit 1\n")
        os.chmod(os.path.join(d, "clang"), 0o755)
        env = {**os.environ, "PATH": d + os.pathsep + os.environ["PATH"], "OXY_NO_CACHE": "1"}
        env.pop("OXY_CC", None)
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "build", path], capture_output=True, text=True, env=env, timeout=240)
        ok = r.returncode == 0 and "clang was used" not in r.stderr
        print("PASS" if ok else "FAIL", "large program goes to gcc")
        if not ok: print(r.stderr[-500:]); failed += 1
# a project of many files: checking an imported function must not go through every other function first
with tempfile.TemporaryDirectory() as d:
    for i in range(300):
        lines = [f'import "m{i-1}"'] if i else []
        lines += [f"fn f{j}(x: int) -> int {{ return x + {j} }}" for j in range(40)]
        lines.append(f"fn chain(x: int) -> int {{ return {f'm{i-1}.chain(x) + 1' if i else 'x'} }}")
        with open(os.path.join(d, f"m{i}.og"), "w") as f: f.write("\n".join(lines) + "\n")
    path = os.path.join(d, "main.og")
    with open(path, "w") as f: f.write("".join(f'import "m{i}"\n' for i in range(300)) + "fn main() { print(m299.chain(0)) }\n")
    try:   # about 2 s on a cloud VM; about 20 s before
        ok = subprocess.run([sys.executable, os.path.join(root, "oxy"), "check", path], capture_output=True, timeout=12).returncode == 0
    except subprocess.TimeoutExpired: ok = False
    print("PASS" if ok else "FAIL", "project of many files")
    failed += not ok
# a long function that moves many lists must not read the whole block again for each one
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "long.og")
    with open(path, "w") as f:
        f.write("fn main() {\n    var all: [[int]] = []\n" + "".join(f"    var p{i} = [{i}]\n    p{i}.push(1)\n    all.push(p{i})\n" for i in range(10000)) + "    print(len(all))\n}\n")
    try:   # about 2 s on a cloud VM; over 30 s before
        ok = subprocess.run([sys.executable, os.path.join(root, "oxy"), "check", path], capture_output=True, timeout=15).returncode == 0
    except subprocess.TimeoutExpired: ok = False
    print("PASS" if ok else "FAIL", "long function")
    failed += not ok
# many variants and many variables: declaring one must not go through all the variants
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "variants.og")
    with open(path, "w") as f:
        f.write("".join(f"enum E{i} {{ {', '.join(f'V{i}_{j}' for j in range(10))} }}\n" for i in range(1000)))
        f.write("".join(f"fn f{i}() {{\n" + "".join(f"    let x{j} = {j}\n" for j in range(20)) + "}\n" for i in range(500)) + "fn main() {}\n")
    try:   # about 2 s on a cloud VM; about 20 s before
        ok = subprocess.run([sys.executable, os.path.join(root, "oxy"), "check", path], capture_output=True, timeout=12).returncode == 0
    except subprocess.TimeoutExpired: ok = False
    print("PASS" if ok else "FAIL", "many variants and variables")
    failed += not ok
sys.exit(1 if failed else 0)
