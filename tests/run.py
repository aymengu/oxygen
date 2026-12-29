#!/usr/bin/env python3
"""Runs every case (from source and from bytecode) against its .out file, then plays snake."""
import glob, os, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
os.chdir(root)
exe = os.path.abspath("oxyc.exe" if os.name == "nt" else "oxyc")
env = {**os.environ, "OXY_THREADS": "4"}

def output(*args):
    r = subprocess.run([exe, *args], capture_output=True, text=True, env=env)
    return r.stdout + r.stderr + f"exit {r.returncode}\n"

failed = 0
with tempfile.TemporaryDirectory() as d:
    for src in sorted(glob.glob("tests/cases/*.og")):
        src = src.replace("\\", "/")
        want = open(src[:-3] + ".out").read()
        ok = output("run", src) == want
        blob = os.path.join(d, "t.ogb")
        if ok and subprocess.run([exe, "build", src, "-o", blob], capture_output=True).returncode == 0:
            ok = output("run", blob) == want
        print("PASS" if ok else "FAIL", src)
        failed += not ok
if os.name != "nt":   # the snake test needs a Unix pseudo-terminal
    failed += subprocess.run([sys.executable, "tests/snake.py"]).returncode != 0
sys.exit(f"{failed} failed" if failed else 0)
