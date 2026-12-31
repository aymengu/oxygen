#!/usr/bin/env python3
"""oxy run keeps compiled programs: it must reuse them, and never run a stale one."""
import os, shutil, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
failed = 0
def check(name, ok):
    global failed
    print("PASS" if ok else "FAIL", name)
    failed += not ok

compiler = os.environ.get("OXY_CC") or next((c for c in ("clang", "gcc") if shutil.which(c)), None)
if os.name == "nt" or not compiler:
    print("skip cache: needs clang or gcc on Linux or macOS")
    sys.exit(0)

with tempfile.TemporaryDirectory() as d:
    def write(name, text):
        with open(os.path.join(d, name), "w") as f: f.write(text)
        return os.path.join(d, name)
    log = os.path.join(d, "compiles")
    wrapper = write("cc.py", f"import subprocess, sys\nopen({log!r}, 'a').write('x')\nsys.exit(subprocess.call(sys.argv[1:]))\n")
    env = {**os.environ, "XDG_CACHE_HOME": os.path.join(d, "cache"), "OXY_CC": f"{sys.executable} {wrapper} {compiler}"}
    env.pop("OXY_NO_CACHE", None)
    def run(*args, **extra):
        before = os.path.getsize(log) if os.path.exists(log) else 0
        r = subprocess.run([sys.executable, os.path.join(root, "oxy"), "run", *args], capture_output=True, text=True, env={**env, **extra}, timeout=120)
        return r.stdout + r.stderr, r.returncode, (os.path.getsize(log) if os.path.exists(log) else 0) - before

    program = write("p.og", "fn main() {\n    print(args())\n    exit(3)\n}\n")
    check("cache: first run compiles", run(program, "a") == ('["a"]\n', 3, 1))
    check("cache: second run reuses, with new arguments", run(program, "b") == ('["b"]\n', 3, 0))
    write("p.og", "fn main() {\n    print(2)\n}\n")
    check("cache: a changed program is rebuilt", run(program) == ("2\n", 0, 1))
    check("cache: --native is not kept", run(program, "--native")[2] == 1 and run(program, "--native")[2] == 1)
    check("cache: OXY_NO_CACHE rebuilds", run(program, OXY_NO_CACHE="1") == ("2\n", 0, 1))
    c = write("c.og", 'extern "stdlib.h" fn atoi(s: str) -> int\nfn main() {\n    print(atoi("7"))\n}\n')
    check("cache: programs calling C are always rebuilt", run(c) == ("7\n", 0, 1) and run(c) == ("7\n", 0, 1))
    blocked = write("not_a_folder", "")
    check("cache: an unusable cache folder still runs", run(program, XDG_CACHE_HOME=blocked) == ("2\n", 0, 1))
sys.exit(bool(failed))
