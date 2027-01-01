#!/usr/bin/env python3
"""Builds and runs every case against its .out file, then plays snake."""
import glob, os, subprocess, sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
os.chdir(root)
oxy = [sys.executable, "oxy"]
env = {**os.environ, "OMP_NUM_THREADS": "4", "OXY_SEED": "42"}

def output(src):
    r = subprocess.run([*oxy, "run", src], capture_output=True, text=True, env=env)
    return r.stdout + r.stderr + f"exit {r.returncode}\n"

failed = 0
for src in sorted(glob.glob("tests/cases/*.og") + glob.glob("tests/cases/*/main.og")):
    src = src.replace("\\", "/")
    ok = output(src) == open(src[:-3] + ".out").read()
    print("PASS" if ok else "FAIL", src)
    failed += not ok
failed += subprocess.run([sys.executable, "tests/editor.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/readme.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/docs.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/tool.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/debug.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/cache.py"]).returncode != 0
failed += subprocess.run([sys.executable, "tests/jsontext.py"]).returncode != 0
for program in ("examples/fuzzy.og", "examples/render.og"):   # real programs, with their own tests
    failed += subprocess.run([*oxy, "test", program], env=env).returncode != 0
if os.name != "nt":   # the snake test needs a Unix pseudo-terminal
    failed += subprocess.run([sys.executable, "tests/snake.py"]).returncode != 0
sys.exit(f"{failed} failed" if failed else 0)
