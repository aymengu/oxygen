#!/usr/bin/env python3
"""Talks to oxy lsp as an editor would: errors in unsaved text, across files, and completion."""
import json, os, queue, subprocess, sys, tempfile, threading
from pathlib import Path

root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, root)
import oxylsp

def main():
    folder = Path(tempfile.mkdtemp(prefix="oxy lsp ")).resolve()
    (folder / "lib.og").write_text('fn twice(n: int) -> int { return n * 2 }\n', encoding="utf-8")
    (folder / "main.og").write_text('fn main() { }\n', encoding="utf-8")
    main_uri, lib_uri = (folder / "main.og").as_uri(), (folder / "lib.og").as_uri()
    server = subprocess.Popen([sys.executable, os.path.join(root, "oxy"), "lsp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    got = queue.Queue()
    threading.Thread(target=oxylsp.read_messages, args=(server.stdout, got), daemon=True).start()
    def send(method, params, number=None):
        body = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, **({"id": number} if number else {})}).encode()
        server.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body); server.stdin.flush()
    def errors(uri):
        while True:
            m = got.get(timeout=30)
            if m.get("method") == "textDocument/publishDiagnostics" and m["params"]["uri"] == uri:
                return [(d["message"], d["range"]["start"]["line"], d["range"]["start"]["character"]) for d in m["params"]["diagnostics"]]
    def change(uri, text): send("textDocument/didChange", {"textDocument": {"uri": uri}, "contentChanges": [{"text": text}]})
    def complete(text, number):
        """Completion at the | in text."""
        head = text[:text.index("|")]
        change(main_uri, text.replace("|", ""))
        send("textDocument/completion", {"textDocument": {"uri": main_uri}, "position": {"line": head.count("\n"), "character": oxylsp.units(head.split("\n")[-1])}}, number)
        while True:
            m = got.get(timeout=30)
            if m.get("id") == number: return {i["label"] for i in m["result"]}
    def expect(what, ok, seen=""):
        if not ok:
            server.kill(); sys.exit(f"FAIL lsp: {what} {seen}")

    send("initialize", {}, 1)
    can = got.get(timeout=30)["result"]["capabilities"]
    expect("capabilities", {"completionProvider", "hoverProvider", "definitionProvider"} <= set(can), can)
    send("textDocument/didOpen", {"textDocument": {"uri": main_uri, "text": 'fn main() { let s = "é😀"; print(nope) }\n'}})
    seen = errors(main_uri)
    expect("error in unsaved text", seen == [("unknown variable 'nope'", 0, 33)], seen)
    change(main_uri, 'import "lib"\nfn main() { print(lib.twice(1)) }\n')
    seen = errors(main_uri)
    expect("errors clear when fixed", seen == [], seen)
    send("textDocument/didOpen", {"textDocument": {"uri": lib_uri, "text": 'fn twice(n: int) -> int { return "x" }\n'}})
    seen = errors(lib_uri)
    expect("unsaved imported file", [m for m, _, _ in seen] == ["return: expected int, got str"], seen)
    change(lib_uri, 'fn twice(n: int) -> int { return n * 2 }\n')
    seen = errors(lib_uri)
    expect("imported file fixed", seen == [], seen)

    program = 'import "lib"\nstruct Point { x: int, y: int }\nfn norm(p: Point) -> int { return p.x }\nfn main() {\n    let start = Point(1, 2)\n    '
    seen = complete(program + "st|\n}\n", 2)
    expect("names", {"start", "norm", "Point", "lib", "print", "while"} <= seen, seen)
    seen = complete(program + "start.|\n}\n", 3)
    expect("fields and methods", {"x", "y", "norm", "len"} <= seen and "while" not in seen, seen)
    seen = complete(program + "lib.|\n}\n", 4)
    expect("imported names", seen == {"twice"}, seen)
    seen = complete(program + 'print("a.|")\n}\n', 5)
    expect("nothing inside a str", seen == set(), seen)

    # hover and go to definition: the | is where the cursor is
    program = """import "lib"
struct Point { x: int, y: int }
enum Shape { Dot, Box(int) }
fn norm(p: Point) -> int { return p.x }
fn main() {
    let start = Point(1, 2)
    print(norm(start), start.y, lib.twice(2), f"é {start.x}", Shape.Dot, "norm")
}
"""
    change(main_uri, program)
    def ask(method, mark, number):
        head = program[:program.index(mark.replace("|", "")) + mark.index("|")]
        send("textDocument/" + method, {"textDocument": {"uri": main_uri}, "position": {"line": head.count("\n"), "character": oxylsp.units(head.split("\n")[-1])}}, number)
        while True:
            m = got.get(timeout=30)
            if m.get("id") == number: return m["result"]
    cases = [("no|rm(start)", main_uri, 3, 3), ("norm(st|art)", main_uri, 5, 8), ("start.|y", main_uri, 1, 23), ("lib.tw|ice", lib_uri, 0, 3),
             ('é {st|art', main_uri, 5, 8), ("{start.|x", main_uri, 1, 15), ("Shape.D|ot", main_uri, 2, 13), ("Po|int(1", main_uri, 1, 7),
             ("return p|.x", main_uri, 3, 8)]
    for i, (mark, uri, line, column) in enumerate(cases):
        where = ask("definition", mark, 20 + i)
        seen = where and (where["uri"], where["range"]["start"]["line"], where["range"]["start"]["character"])
        expect("definition of " + mark, seen == (uri, line, column), seen)
    shown = ask("hover", "lib.tw|ice", 40)["contents"]["value"]
    expect("hover", "fn twice(n: int) -> int" in shown, shown)
    expect("no definition in a str", ask("definition", '"no|rm")', 41) is None)
    expect("no hover on a built-in", ask("hover", "pri|nt(norm", 42) is None)

    # a file in a folder:  import "folder/name"
    project = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases", "folders", "main.og")
    with open(project, encoding="utf-8") as f: source = f.read()
    found = oxylsp.module_file(project, "shapes", {})[0]
    expect("a file in a folder", found and found.replace("\\", "/").endswith("folders/core/shapes.og"), found)
    names = {i["label"] for i in oxylsp.completions(source + "fn f() { shapes.", source.count("\n"), 16, project, {})}
    expect("names from a file in a folder", {"describe", "total", "Here"} <= names, names)
    send("shutdown", {}, 9); send("exit", {})
    expect("exit", server.wait(timeout=30) == 0)
    print("PASS lsp")

main()
