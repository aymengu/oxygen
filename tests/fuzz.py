#!/usr/bin/env python3
"""Damage sources and bytecode at random; the compiler and VM must fail cleanly, never crash."""
import os, random, subprocess, sys, glob, tempfile
exe = os.path.abspath(sys.argv[1]); random.seed(1); bad = 0
os.environ["ASAN_OPTIONS"] = "detect_leaks=0:allocator_may_return_null=1:exitcode=99"
os.environ["UBSAN_OPTIONS"] = "halt_on_error=1:exitcode=98"
d = tempfile.mkdtemp(); files = glob.glob("tests/cases/*.og") + glob.glob("examples/*.og")
def go(path):
    global bad
    try:
        r = subprocess.run([exe, "run", path], capture_output=True, timeout=0.5, stdin=subprocess.DEVNULL,
                           env={**os.environ, "OXY_THREADS": "3"})
    except subprocess.TimeoutExpired: return
    if r.returncode not in (0, 1, 101):
        bad += 1
        if bad <= 3: print(r.returncode, r.stderr.decode(errors="replace")[:1500])
for i in range(1500):
    s = bytearray(open(random.choice(files), "rb").read())
    for _ in range(random.randint(1, 4)):
        p = random.randrange(len(s)); s[p:p + random.randint(0, 8)] = random.choice([b"", b"{", b"}", b"[", b"\n", b"9999", b'"', b"x", b" = ", s[:9]])
    path = f"{d}/f.og"; open(path, "wb").write(s); go(path)
ok = [f for f in files if subprocess.run([exe, "build", f, "-o", f"{d}/{os.path.basename(f)}b"], capture_output=True).returncode == 0]
blobs = [open(f"{d}/{os.path.basename(f)}b", "rb").read() for f in ok if "snake" not in f]
for i in range(3000):
    s = bytearray(random.choice(blobs))
    for _ in range(random.randint(1, 4)):
        p = random.randrange(8, len(s)); s[p] = random.choice([0, 1, 2, 5, 127, 255, random.randrange(256)])
    path = f"{d}/f.ogb"; open(path, "wb").write(s); go(path)
print("crashes:", bad); sys.exit(bool(bad))
