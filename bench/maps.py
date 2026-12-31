#!/usr/bin/env python3
"""Map increments, Oxygen against C++ std::unordered_map: best of 11 run times in seconds. Needs gcc and g++."""
import os, subprocess, sys, tempfile, time
here = os.path.dirname(os.path.abspath(__file__))

with tempfile.TemporaryDirectory() as d:
    for n in ("seq", "scattered", "big", "big_scattered", "str"):
        src, ox, cpp = os.path.join(here, "maps", n), os.path.join(d, "ox"), os.path.join(d, "cpp")
        subprocess.run([sys.executable, os.path.join(here, "..", "oxy"), "build", src + ".og", "-o", ox], check=True, env={**os.environ, "OXY_CC": "gcc"})
        subprocess.run(["g++", "-O3", "-std=c++17", "-o", cpp, src + ".cpp"], check=True)
        best, outs = [], set()
        for exe in (ox, cpp):
            times = []
            for _ in range(11):
                start = time.perf_counter()
                outs.add(subprocess.run([exe], check=True, capture_output=True, text=True).stdout)
                times.append(time.perf_counter() - start)
            best.append(min(times))
        print(f"{n:14} Oxygen {best[0]:.3f}  C++ {best[1]:.3f}" + ("" if len(outs) == 1 else "  OUTPUTS DIFFER"), flush=True)
