#!/usr/bin/env python3
"""Shapes that large or generated programs have: long 'else if' chains, long expressions and long literals."""
import os, subprocess, sys, tempfile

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
sys.exit(1 if failed else 0)
