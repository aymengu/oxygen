#!/usr/bin/env python3
"""--debug must point the C at the .og lines, in every file, and leave normal builds alone."""
import os, shutil, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
oxy = [sys.executable, os.path.join(root, "oxy")]
failed = 0
def check(name, ok):
    global failed
    print("PASS" if ok else "FAIL", name)
    failed += not ok

with tempfile.TemporaryDirectory() as d:
    def write(name, text):
        with open(os.path.join(d, name), "w") as f: f.write(text)
        return os.path.join(d, name)
    write("util.og", "fn twice(x: int) -> int {\n    let y = x * 2\n    return y\n}\n")
    main = write("main.og", 'import "util"\nfn main() {\n    let xs = [1, 5].map(fn(v: int) -> int {\n        return util.twice(v)\n    })\n    print(xs)\n}\n')
    def run(*args): return subprocess.run(args, capture_output=True, text=True, timeout=120)
    plain, debug = run(*oxy, "c", main).stdout, run(*oxy, "c", main, "--debug").stdout
    check("debug: a normal build has no #line", "#line" not in plain)
    for place in ('2 "', '3 "', '4 "'):
        check(f"debug: #line {place[0]}", "#line " + place in debug)
    check("debug: imported file is named", 'util.og"' in debug)
    exe = os.path.join(d, "prog.exe")
    built = run(*oxy, "build", main, "--debug", "-o", exe)
    check("debug: builds and runs", built.returncode == 0 and run(exe).stdout == "[2, 10]\n")
    if shutil.which("gdb") and sys.platform.startswith("linux"):
        out = run("gdb", "-batch", "-nx", "-ex", "break util.og:3", "-ex", "run", "-ex", "print o_y", "-ex", "bt", exe).stdout
        check("debug: gdb stops in an imported file and prints a local", "$1 = 2" in out and "util.og:3" in out and "main.og:4" in out)
    else:
        print("skip debug: gdb not found")
sys.exit(bool(failed))
