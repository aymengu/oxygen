import subprocess, time, statistics, os, sys
here = os.path.dirname(os.path.abspath(__file__)); os.chdir(here)
OXY = os.path.abspath(sys.argv[1])   # path to the oxygen project, with oxyc built
def sh(cmd, **kw): return subprocess.run(cmd, check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL, **kw).stdout.strip()
for b in sys.argv[2:] or ["primes", "loop", "calls", "arrays"]:
    sh(["gcc", "-O3", f"{b}/{b}.c", "-o", f"{b}/c.bin"])
    sh(["rustc", "-C", "opt-level=3", "-C", "overflow-checks=on", "-o", f"{b}/rs.bin", f"{b}/{b}.rs"])
    sh(["python3", f"{OXY}/oxy", "build", f"{b}/{b}.og"], env={**os.environ, "OXY_CC": "gcc"})
    native = next(p for p in (f"{b}/{b}", f"{b}/{b}.exe") if os.path.exists(p))
    runs = {"Rust (checked)": [f"{b}/rs.bin"], "C (gcc -O3)": [f"{b}/c.bin"], "Node": ["node", f"{b}/{b}.js"],
            "Oxygen native (oxy)": [native], "Python": ["python3", f"{b}/{b}.py"]}
    outs = set()
    for name, cmd in runs.items():
        t = []
        for _ in range(5):
            s = time.perf_counter(); outs.add(sh(cmd)); t.append(time.perf_counter() - s)
        print(f"{b:7} {name:22} {statistics.median(t):7.3f}", flush=True)
    print(b, "outputs:", outs)
