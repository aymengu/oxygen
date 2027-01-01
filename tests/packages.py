#!/usr/bin/env python3
"""Checks oxy add, install, update and remove against git repositories made here."""
import json, os, shutil, subprocess, sys, tempfile

root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
oxy = [sys.executable, os.path.join(root, "oxy")]
failed = 0

def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f: f.write(text)

def commit(repo, **files):
    for name, text in files.items():
        write(os.path.join(repo, name.replace("_og", ".og").replace("_json", ".json")), text)
    if not os.path.isdir(os.path.join(repo, ".git")): subprocess.run(["git", "init", "-q", repo], check=True)
    git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)

def check(name, args, code, *parts):
    global failed
    r = subprocess.run([*oxy, *args], cwd=app, capture_output=True, text=True)
    out = r.stdout + r.stderr
    ok = r.returncode == code and all(p in out for p in parts)
    print("PASS" if ok else "FAIL", name)
    if not ok: print(out); failed += 1

def manifest():
    with open(os.path.join(app, "oxy.json")) as f: return json.load(f)

with tempfile.TemporaryDirectory() as d:
    app, greet, words, bad = (os.path.join(d, n) for n in ("app", "greet", "words", "bad"))
    commit(words, words_og="fn loud(s: str) -> str { return upper(s) }\n")
    commit(greet, greet_og='import "words"\nimport "extra"\nfn hello(n: str) -> str { return words.loud(extra.hi() + " " + n) }\n',
           extra_og='fn hi() -> str { return "hi" }\n', oxy_json=json.dumps({"dependencies": {"words": {"git": "../words"}}}))
    main = 'import "greet"\nfn main() { print(greet.hello("ann")) }\n'
    write(os.path.join(app, "main.og"), main)

    check("import before adding", ["run", "main.og"], 1, "oxy add <git url>")
    check("add brings what the package needs", ["add", "../greet"], 0, "added greet")
    check("a package and its package run", ["run", "main.og"], 0, "HI ANN")
    ok = list(manifest()["dependencies"]) == ["greet"] and sorted(manifest()["lock"]) == ["greet", "words"]
    print("PASS" if ok else "FAIL", "oxy.json"); failed += not ok

    commit(words, words_og='fn loud(s: str) -> str { return upper(s) + "!" }\n')
    shutil.rmtree(os.path.join(app, "oxy_modules"))
    check("deleted packages are reported", ["run", "main.og"], 1, "run  oxy install")
    check("install fetches", ["install"], 0, "2 package(s) ready, 2 fetched")
    check("install keeps the pinned commit", ["run", "main.og"], 0, "HI ANN\n")
    check("install again fetches nothing", ["install"], 0, "0 fetched")
    check("update moves on", ["update"], 0, "updated words")
    check("updated code runs", ["run", "main.og"], 0, "HI ANN!")
    write(os.path.join(app, "sub", "deep.og"), main)
    check("a program in a folder below", ["run", "sub/deep.og"], 0, "HI ANN!")

    write(os.path.join(app, "extra.og"), "fn hi() -> str { return \"no\" }\n")
    write(os.path.join(app, "clash.og"), 'import "extra"\nimport "greet"\nfn main() {}\n')
    check("two files of one name", ["check", "clash.og"], 1, "two files are imported as 'extra'")

    commit(words, words_og='struct Word { s: str }\nfn loud(s: str) -> str { return upper(s) + "!" }\nfn add(w: Word, o: Word) -> Word { return Word(w.s + o.s) }\n')
    write(os.path.join(app, "hint.og"), 'import "words"\nfn main() { let w = words.Word("a"); print(w.add(w)) }\n')
    write(os.path.join(app, "hint2.og"), 'import "words"\nfn main() { let w: Word = words.Word("a") }\n')
    check("update one package", ["update", "words"], 0, "updated words")
    check("hint for a method from a file", ["check", "hint.og"], 1, "write words.add(x, ...)")
    check("hint for a type from a file", ["check", "hint2.og"], 1, "use 'words.Word'")

    before = manifest()
    commit(bad, readme_txt="no code\n")
    check("not a package", ["add", "../bad"], 1, "no bad.og")
    commit(bad, bad_og="fn f() {}\n", oxy_json=json.dumps({"dependencies": {"words": {"git": "../greet"}}}))
    check("two packages of one name", ["add", "../bad"], 1, "two different packages")
    check("a ref that is not there", ["add", "../words", "--ref", "v9"], 1, "there is no 'v9'")
    check("an option as a url", ["add", "--upload-pack=x"], 1, "usage")
    ok = manifest() == before and os.path.isfile(os.path.join(app, "oxy_modules", "greet", "greet.og"))
    print("PASS" if ok else "FAIL", "a failed add changes nothing"); failed += not ok

    check("remove takes what nothing else needs", ["remove", "greet"], 0, "removed greet")
    ok = manifest()["lock"] == {} and not os.listdir(os.path.join(app, "oxy_modules"))
    print("PASS" if ok else "FAIL", "nothing left"); failed += not ok
    write(os.path.join(app, "oxy_modules", "stray", "stray.og"), "fn f() {}\n")
    write(os.path.join(app, "stray.main.og"), 'import "stray"\nfn main() {}\n')
    check("a folder that oxy.json does not list", ["check", "stray.main.og"], 1, "there is no stray.og")
    write(os.path.join(app, "oxy.json"), '{"dependencies": {"../x": {"git": "y"}}}')
    check("a name that is a path", ["install"], 1, "cannot be a package name")
sys.exit(1 if failed else 0)
