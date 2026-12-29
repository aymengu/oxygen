#!/usr/bin/env python3
"""Damage sources at random; the compiler must report an error, never show a Python traceback."""
import glob, os, random, subprocess, sys, tempfile
os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
random.seed(1); bad = 0
files = sorted(glob.glob("tests/cases/*.og") + glob.glob("examples/*.og"))
with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "f.og")
    for i in range(1500):
        s = bytearray(open(random.choice(files), "rb").read())
        for _ in range(random.randint(1, 4)):
            p = random.randrange(len(s) + 1)
            s[p:p + random.randint(0, 8)] = random.choice([b"", b"{", b"}", b"[", b"\n", b"9999", b'"', b"x", b" = ", s[:9]])
        with open(path, "wb") as f: f.write(s)
        r = subprocess.run([sys.executable, "oxy", "check", path], capture_output=True, timeout=10)
        if r.returncode not in (0, 1) or b"Traceback" in r.stderr:
            bad += 1
            if bad <= 3: print(r.returncode, r.stderr.decode(errors="replace")[-800:])
print("crashes:", bad); sys.exit(bool(bad))
