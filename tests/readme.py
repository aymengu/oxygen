#!/usr/bin/env python3
"""Keeps the percentages in the README's roadmap in step with its check boxes.
python tests/readme.py          fails if they differ
python tests/readme.py --fix    rewrites them"""
import os, re, sys

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "README.md")
with open(path, encoding="utf-8") as f: text = f.read()
head, mark, road = text.partition("\n## Roadmap to 1.0\n")
if not mark: sys.exit("FAIL README.md: no roadmap")

def percent(done, total): return f"{100 * done // total}% ({done}/{total})"   # rounded down: 100% means all done

parts = re.split(r"(?m)^(### .+?)(?: · \d+% \(\d+/\d+\))?$", road)
rows, done_all, total_all = [], 0, 0
for i in range(1, len(parts), 2):
    boxes = re.findall(r"(?m)^- \[([ x])\] ", parts[i + 1])
    done, total = boxes.count("x"), len(boxes)
    if not total: continue
    rows.append(f"| {parts[i][4:]} | {percent(done, total)} |")
    parts[i] += f" · {percent(done, total)}"
    done_all += done; total_all += total
table = "\n".join(["<!-- progress -->", f"**Overall: {percent(done_all, total_all)}**", "", "| Area | Done |", "|---|---|", *rows, "<!-- /progress -->"])
road, found = re.subn(r"<!-- progress -->.*?<!-- /progress -->", lambda _: table, "".join(parts), flags=re.S)
if not found: sys.exit("FAIL README.md: no progress markers")
new = head + mark + road

if "--fix" in sys.argv:
    with open(path, "w", encoding="utf-8", newline="\n") as f: f.write(new)
    print(f"README roadmap: {percent(done_all, total_all)}")
elif new != text: sys.exit("FAIL README.md percentages are out of date: run  python tests/readme.py --fix")
else: print("PASS README.md roadmap")
