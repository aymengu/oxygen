#!/usr/bin/env python3
"""Builds and runs every case against its .out file, then plays snake."""
import difflib, glob, os, subprocess, sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
os.chdir(root)
oxy = [sys.executable, "oxy"]
env = {**os.environ, "OMP_NUM_THREADS": "4", "OXY_SEED": "42"}

def output(src):
    r = subprocess.run([*oxy, "run", src], capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL)
    return r.stdout + r.stderr + f"exit {r.returncode}\n"

failed = []
def result(name, ok):
    if ok: return
    failed.append(name)
    if os.environ.get("GITHUB_ACTIONS"): print(f"::error::failed: {name}", flush=True)   # shown on the run's page

def check(name, command, **options):
    sys.stdout.flush()
    result(name, subprocess.run(command, **options).returncode == 0)

for src in sorted(glob.glob("tests/cases/*.og") + glob.glob("tests/cases/*/main.og")):
    src = src.replace("\\", "/")
    seen, wanted = output(src), open(src[:-3] + ".out").read()
    ok = seen == wanted
    print("PASS" if ok else "FAIL", src)
    if not ok: sys.stdout.writelines(difflib.unified_diff(wanted.splitlines(True), seen.splitlines(True), "expected", "got"))
    result(src, ok)
for script in ("editor", "lsp", "readme", "docs", "tool", "debug", "cache", "jsontext", "packages", "big"):
    check(f"tests/{script}.py", [sys.executable, f"tests/{script}.py"])
for program in ("examples/fuzzy.og", "examples/render.og"):   # real programs, with their own tests
    check(program, [*oxy, "test", program], env=env)
check("examples/neon_rush.og", [*oxy, "check", "examples/neon_rush.og"], env=env)   # a window game: type checked only
if os.name != "nt":   # the snake test needs a Unix pseudo-terminal
    check("tests/snake.py", [sys.executable, "tests/snake.py"])
sys.exit(f"{len(failed)} failed: {', '.join(failed)}" if failed else 0)
