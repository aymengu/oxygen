#!/usr/bin/env python3
"""The VS Code files must parse, and highlight every keyword and built-in the compiler knows."""
import json, os, re, runpy, sys

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
vscode = os.path.join(root, "editors", "vscode")
def load(*path):
    with open(os.path.join(vscode, *path), encoding="utf-8") as f: return json.load(f)

load("package.json"); load("language-configuration.json")
grammar = json.dumps(load("syntaxes", "oxygen.tmLanguage.json"))
oxy = runpy.run_path(os.path.join(root, "oxyc.py"), run_name="oxyc")
words = set(re.findall(r"[A-Za-z_]\w*", grammar))
missing = sorted((oxy["KEYWORDS"] | oxy["BUILTINS"] | set(oxy["MATH"]) | set(oxy["HELPERS"])) - words)
print("FAIL editor: not highlighted: " + ", ".join(missing) if missing else "PASS editor grammar")
sys.exit(bool(missing))
