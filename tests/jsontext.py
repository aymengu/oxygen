#!/usr/bin/env python3
"""Checks import "json" against Python's json, on random documents and damaged ones."""
import json, os, random, subprocess, sys, tempfile

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
PROGRAM = '''import "json"
fn main() {
    for path in args() {
        let doc, err = json.parse(read_file(path))
        if err == "" { print(json.encode(doc)) } else { print("error") }
    }
}
'''
rng = random.Random(7)
def text(): return "".join(rng.choice(['a', ' ', '"', '\\', '/', '\n', '\t', '\r', '\x01', '\x1f', '\x7f', 'é', '€', '😀', '{', ',']) for _ in range(rng.randrange(6)))
def value(depth):
    k = rng.randrange(8 if depth < 4 else 6)
    if k == 0: return None
    if k == 1: return rng.random() < .5
    if k == 2: return rng.choice([0, -1, 7, 2**53 + 1, 2**63 - 1, -2**63])
    if k == 3: return rng.choice([0.5, -0.0, 2.0, 1e300, -1.5e-7, rng.random() * 1000])
    if k in (4, 5): return text()
    if k == 6: return [value(depth + 1) for _ in range(rng.randrange(4))]
    return {text(): value(depth + 1) for _ in range(rng.randrange(4))}

def expected(doc):
    """What Python reads, or 'error'. NaN, numbers too large and half surrogate pairs are not JSON."""
    def no(_): raise ValueError
    def real(s):
        x = float(s)
        if x in (float("inf"), float("-inf")): raise ValueError
        return x
    try:
        v = json.loads(doc, parse_constant=no, parse_float=real)
        json.dumps(v, ensure_ascii=False).encode("utf-8")
    except (ValueError, UnicodeError): return "error"
    return v

def same(a, b):
    if type(a) is int and type(b) is float: return float(a) == b   # beyond 64 bits an int is read as a float
    if type(a) is not type(b): return False
    if isinstance(a, list): return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict): return list(a) == list(b) and all(same(a[k], b[k]) for k in a)
    return a == b

docs = []
for i in range(600):
    d = json.dumps(value(0), ensure_ascii=rng.random() < .5, indent=rng.choice([None, None, 2]))
    docs.append(d)
    for _ in range(3):   # damaged
        at = rng.randrange(len(d) + 1)
        docs.append(d[:at] + rng.choice(['', '', ',', ']', '}', '"', '0', '.', 'e', 'E', '+', '-', '\\', 'u', 'x', ' ']) + d[at + rng.randrange(2):])
docs += ['', ' ', '01', '-', '1.', '.5', '1e', '1E5', '1e+5', '[1,]', '{"a":1,}', '"\\ud800"', '"\\udc00"', '9223372036854775808', 'NaN', '1e999', '[' * 100000, '[' * 400 + ']' * 400]

failed = 0
with tempfile.TemporaryDirectory() as d:
    src, exe = os.path.join(d, "t.og"), os.path.join(d, "t.exe")
    open(src, "w").write(PROGRAM)
    subprocess.run([sys.executable, os.path.join(root, "oxy"), "build", src, "-o", exe], check=True, capture_output=True)
    names = []
    for i, doc in enumerate(docs):
        names.append(str(i))
        with open(os.path.join(d, names[-1]), "w", encoding="utf-8", newline="") as f: f.write(doc)
    for start in range(0, len(docs), 200):
        r = subprocess.run([exe, *names[start:start + 200]], cwd=d, capture_output=True, timeout=60)
        lines = r.stdout.decode("utf-8").split("\n")[:-1]
        chunk = docs[start:start + 200]
        if r.returncode or len(lines) != len(chunk):
            print("FAIL json: exit", r.returncode, r.stderr[-300:]); failed += 1; continue
        for doc, out in zip(chunk, lines):
            want = expected(doc) if doc.count("[") < 1000 else "error"
            got = "error" if out == "error" else expected(out)
            ok = same(want, got) if out != "error" and want != "error" else out == "error" and want == "error"
            if not ok:
                failed += 1
                if failed < 8: print("FAIL json:", repr(doc[:120]), "->", repr(out[:120]))
print(f"{'FAIL' if failed else 'PASS'} json: {len(docs)} documents against Python, {failed} differ")
sys.exit(bool(failed))
