#!/usr/bin/env python3
"""Runs every ```og example in docs/TUTORIAL.md against its ```out block, and checks that
docs/REFERENCE.md names every built-in."""
import os, re, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, root)
import oxyc

def read(name):
    with open(os.path.join(root, "docs", name), encoding="utf-8") as f: return f.read()

failed = 0
examples = re.findall(r"```og\n(.*?)```\n```out\n(.*?)```", read("TUTORIAL.md"), re.S)
if len(examples) != read("TUTORIAL.md").count("```og\n"): sys.exit("FAIL docs: an example has no ```out block")
with tempfile.TemporaryDirectory() as tmp:
    for i, (code, want) in enumerate(examples, 1):
        path = os.path.join(tmp, f"example{i}.og")
        with open(path, "w", encoding="utf-8") as f: f.write(code)
        commands = ["run", "test"] if "fn test_" in code else ["run"]
        for command in commands:
            r = subprocess.run([sys.executable, os.path.join(root, "oxy"), command, path], capture_output=True, text=True)
            if r.returncode or command == "run" and r.stdout != want:
                print(f"FAIL docs: tutorial example {i} ({command})\n{r.stdout}{r.stderr}"); failed += 1

reference = read("REFERENCE.md")
names = oxyc.BUILTINS | oxyc.MORE_BUILTINS | set(oxyc.HELPERS) | set(oxyc.MATH) | set(oxyc.UI)
missing = sorted(n for n in names if not re.search(rf"\b{n}\(", reference))
if missing: print("FAIL docs: not in the reference:", ", ".join(missing)); failed += 1
if not failed: print(f"PASS docs: {len(examples)} examples, {len(names)} built-ins")
sys.exit(1 if failed else 0)
