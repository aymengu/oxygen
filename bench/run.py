#!/usr/bin/env python3
"""Run time, compile time, out-of-bounds behavior and program size for each language."""
import os, statistics, subprocess, sys, tempfile, time
here = os.path.dirname(os.path.abspath(__file__)); os.chdir(here)
oxy = os.path.join(here, "..", "oxy")
names = sys.argv[1:] or ["primes", "loop", "calls", "arrays", "structs", "lists"]
langs = ["Oxygen", "Rust", "C++", "C", "Python"]
ext = {"Oxygen": "og", "Rust": "rs", "C++": "cpp", "C": "c", "Python": "py"}
env = {**os.environ, "OXY_CC": "gcc"}

def build(lang, src, out):
    return {"Oxygen": [sys.executable, oxy, "build", src, "-o", out],
            "Rust": ["rustc", "-C", "opt-level=3", "-C", "overflow-checks=on", "-o", out, src],
            "C++": ["g++", "-O3", "-std=c++17", "-o", out, src],
            "C": ["gcc", "-O3", "-o", out, src],
            "Python": [sys.executable, "-c", "import py_compile,sys; py_compile.compile(sys.argv[1], sys.argv[2], doraise=True)", src, out]}[lang]

def timed(cmd):
    start = time.perf_counter()
    out = subprocess.run(cmd, check=True, capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL).stdout.strip()
    return time.perf_counter() - start, out

# each program reads one element past the end of a 3-element array, at an index known only at run time
bad = {
    "Oxygen": "fn main() {\n    let a = [1, 2, 3]\n    print(a[3 + random(1)])\n}\n",
    "Rust": "fn main() { let a = [1, 2, 3]; println!(\"{}\", a[std::hint::black_box(3)]); }\n",
    "C++": "#include <array>\n#include <iostream>\nint main(){ std::array<int,3> a{1,2,3}; volatile int i=3; std::cout << a[i] << '\\n'; }\n",
    "C": "#include <stdio.h>\nint main(){ int a[3]={1,2,3}; volatile int i=3; printf(\"%d\\n\", a[i]); }\n",
    "Python": "a = [1, 2, 3]\nprint(a[3])\n"}

with tempfile.TemporaryDirectory() as d:
    for n in names:
        outs = set()
        for lang in langs:
            src, out = f"{n}/{n}.{ext[lang]}", os.path.join(d, f"{n}-{ext[lang]}")
            compile_s = statistics.median(timed(build(lang, src, out))[0] for _ in range(5))
            run = [sys.executable, src] if lang == "Python" else [out]
            times = []
            for _ in range(5):
                t, o = timed(run); times.append(t); outs.add(o)
            print(f"{n:7} {lang:7} run {statistics.median(times):7.3f}  compile {compile_s:6.3f}", flush=True)
        print(n, "outputs:", outs)
    for lang in langs:
        src, out = os.path.join(d, f"bad.{ext[lang]}"), os.path.join(d, f"bad-{ext[lang]}")
        open(src, "w").write(bad[lang]); timed(build(lang, src, out))
        r = subprocess.run([sys.executable, src] if lang == "Python" else [out], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        print(f"out-of-bounds {lang:7} exit {r.returncode}  {(r.stdout + r.stderr).strip().splitlines()[-1:]}")
