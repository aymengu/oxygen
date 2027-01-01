"""oxy lsp: a small language server. It reports errors while you type and completes names.

Each check runs in its own process (oxy lsp-check), so a slow or broken one cannot take the server down
and nothing is left over from one check to the next."""
import json, os, queue, re, subprocess, sys, threading
from pathlib import Path
from urllib.parse import unquote, urlparse

import oxyc

WAIT = 0.25      # seconds without typing before checking
TIMEOUT = 10     # for one check

# ---------- checking ----------
def diagnose(path, unsaved):
    """The errors of the program at path as [{file, line, column, message}]; line from 1, column from 1 or 0."""
    files = []
    try:
        gen = oxyc.Gen(*oxyc.load(path, files, unsaved))
        gen.folder, gen.checking = os.path.dirname(path) or '.', True
        gen.program()
    except (oxyc.Err, oxyc.Errors) as caught:
        found = []
        for x in caught.found if isinstance(caught, oxyc.Errors) else [caught]:
            number, line = divmod(x.line, oxyc.SPAN)
            found.append({'file': files[number][0], 'line': line, 'column': getattr(x.line, 'col', 0), 'message': oxyc.plain_message(x.msg)})
        return found
    except RecursionError: return [{'file': path, 'line': 1, 'column': 0, 'message': 'an expression or block is nested too deeply'}]
    except (OSError, SystemExit, oxyc.oxypkg.Fail) as x: return [{'file': path, 'line': 1, 'column': 0, 'message': str(x)}]
    return []

def check_stdin():
    request = json.load(sys.stdin)
    json.dump(diagnose(request['path'], request['unsaved']), sys.stdout)

def run_check(path, unsaved):
    """diagnose() in another process. None when it failed, so the last errors stay."""
    me = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'oxyc.py')
    try:
        r = subprocess.run([sys.executable, me, 'lsp-check'], input=json.dumps({'path': path, 'unsaved': unsaved}),
                           capture_output=True, text=True, timeout=TIMEOUT)
        return json.loads(r.stdout)
    except (subprocess.TimeoutExpired, ValueError, OSError): return None

# ---------- positions ----------
def units(text):
    """Length as editors count it, in UTF-16 units."""
    return len(text) + sum(ord(ch) > 0xffff for ch in text)

def before(line, character):
    """The part of line in front of an editor's column."""
    n = 0
    for i, ch in enumerate(line):
        if n >= character: return line[:i]
        n += units(ch)
    return line

def diagnostic(e, text):
    lines = text.split('\n')
    n = max(e['line'] - 1, 0)
    line = lines[n].rstrip('\r') if n < len(lines) else ''
    start = units(line[:e['column'] - 1]) if e['column'] else units(line) - units(line.lstrip())
    return {'range': {'start': {'line': n, 'character': start}, 'end': {'line': n, 'character': max(units(line), start + 1)}},
            'severity': 1, 'source': 'oxy', 'message': e['message']}

# ---------- completion ----------
# These read the text with patterns rather than the parser, because a file being typed rarely parses.
FUNCTION, VARIABLE, FIELD, MODULE, KEYWORD, ENUM, CONSTANT, STRUCT, VARIANT = 3, 6, 5, 9, 14, 13, 21, 22, 20
HIDDEN = {'lambda'}

def strip(text):
    """The text without comments and with empty strings, so that words inside them are not taken as code."""
    return re.sub(r'"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', lambda m: '""' if m[0][0] == '"' else '\n' * m[0].count('\n'), text, flags=re.S)

def declarations(code):
    """The top-level names of a file: {name: (kind, detail)}, the fields of its structs, and its variants."""
    names, fields, variants = {}, {}, {}
    for m in re.finditer(r'^[ \t]*fn\s+(\w+)\s*((?:\[[^\]\n]*\])?\s*\([^{\n]*)', code, re.M):
        names[m[1]] = (FUNCTION, 'fn ' + m[1] + m[2].strip())
    for m in re.finditer(r'^[ \t]*extern\s+""[^\n]*?\bfn\s+(\w+)\s*(\([^\n]*)', code, re.M):
        names[m[1]] = (FUNCTION, 'fn ' + m[1] + m[2].strip())
    for m in re.finditer(r'^[ \t]*struct\s+(\w+)[^{\n]*\{([^}]*)\}', code, re.M):
        names[m[1]] = (STRUCT, 'struct ' + m[1])
        fields[m[1]] = re.findall(r'(\w+)\s*:\s*((?:fn\s*\([^)]*\)(?:\s*->\s*[\w\[\]]+)?|[^,\n}]+))', m[2])
    for m in re.finditer(r'^[ \t]*enum\s+(\w+)[^{\n]*\{([^}]*)\}', code, re.M):
        names[m[1]] = (ENUM, 'enum ' + m[1])
        variants[m[1]] = re.findall(r'(\w+)(?:\([^)]*\))?', m[2])
    for m in re.finditer(r'^let\s+(\w+)', code, re.M):
        names[m[1]] = (CONSTANT, 'let ' + m[1])
    return names, fields, variants

def local_names(code):
    """The parameters and variables of the function the text ends in, with their type when it is written or evident."""
    starts = [m.start() for m in re.finditer(r'^[ \t]*fn\s+\w+', code, re.M)]
    body, found = code[starts[-1]:] if starts else '', {}
    for m in re.finditer(r'\b(?:let|var)\s+(\w+)(?:\s*:\s*([\w.\[\]{}: ]+?))?\s*=\s*(?:([A-Z]\w*)\s*\()?', body):
        found[m[1]] = (m[2] or m[3] or '').strip()
    for m in re.finditer(r'[(,]\s*(?:var\s+)?(\w+)\s*:\s*([\w.]*)', body): found.setdefault(m[1], m[2])
    for m in re.finditer(r'\bfor\s+(\w+)(?:\s*,\s*(\w+))?\s+in\b', body):
        for n in m.groups():
            if n: found.setdefault(n, '')
    return found

def item(name, kind, detail=''):
    return {'label': name, 'kind': kind, **({'detail': detail} if detail else {})}

def completions(text, line, character, path, unsaved):
    lines = text.split('\n')
    if line >= len(lines): return []
    head = before(lines[line], character)
    if re.search(r'//|^[^"]*(?:"(?:\\.|[^"\\])*"[^"]*)*"(?:\\.|[^"\\])*$', head) and not re.search(r'\{[^}"]*$', head): return []   # in a comment or str
    code = strip('\n'.join(lines[:line] + [head]))
    everything = strip('\n'.join(lines))
    names, fields, variants = declarations(everything)
    local = local_names(code)
    imports = re.findall(r'^[ \t]*import\s+"(\w+)"', '\n'.join(lines), re.M)

    def module(name):
        file = os.path.join(os.path.dirname(path), name + '.og')
        source = unsaved.get(os.path.realpath(file))
        if source is None:
            if os.path.isfile(file):
                try: source = Path(file).read_text(encoding='utf-8-sig')
                except (OSError, UnicodeDecodeError): source = ''
            else: source = oxyc.MODULES.get(name, '')
        return declarations(strip(source))

    dot = re.search(r'([\w\])"]*)\.(\w*)$', head)
    if dot and not re.fullmatch(r'\d+', dot[1]):
        owner = dot[1]
        if owner in imports and owner not in local:
            theirs, _, their_variants = module(owner)
            return [item(n, k, d) for n, (k, d) in theirs.items()] + [item(v, VARIANT, e) for e, vs in their_variants.items() for v in vs]
        if owner in variants: return [item(v, VARIANT, owner) for v in variants[owner]]
        kind = local.get(owner, '')
        if '.' in kind:
            where, kind = kind.split('.', 1)
            fields = module(where)[1]
        out = [item(f, FIELD, t.strip()) for f, t in fields.get(kind, [])]
        out += [item(n, k, d) for n, (k, d) in names.items() if k == FUNCTION and n != 'main' and re.search(r'\(\s*(?:var\s+)?\w+\s*:', d)]
        have = {i['label'] for i in out}
        return out + [item(n, FUNCTION, 'built-in') for n in sorted((oxyc.BUILTINS | oxyc.MORE_BUILTINS | set(oxyc.HELPERS)) - have)]

    out = {n: item(n, VARIABLE, t) for n, t in local.items()}
    for n, (k, d) in names.items(): out.setdefault(n, item(n, k, d))
    for e, vs in variants.items():
        for v in vs: out.setdefault(v, item(v, VARIANT, e))
    for n in imports: out.setdefault(n, item(n, MODULE))
    for n in sorted(oxyc.KEYWORDS - HIDDEN): out.setdefault(n, item(n, KEYWORD))
    for n in sorted(oxyc.BUILTINS | oxyc.MORE_BUILTINS | set(oxyc.HELPERS) | {'get', 'set', 'has', 'del', 'sort'}): out.setdefault(n, item(n, FUNCTION, 'built-in'))
    return list(out.values())

# ---------- protocol ----------
def to_path(uri):
    parts = urlparse(uri)
    if parts.scheme != 'file': return None
    path = unquote(parts.path)
    if os.name == 'nt':
        path = '//' + parts.netloc + path if parts.netloc else re.sub(r'^/(?=[A-Za-z]:)', '', path)
    return path

def read_messages(stream, into):
    try:
        while True:
            length = 0
            while True:
                header = stream.readline()
                if not header: return into.put(None)
                if header == b'\r\n': break
                name, _, value = header.partition(b':')
                if name.lower() == b'content-length': length = int(value)
            into.put(json.loads(stream.read(length)))
    except (ValueError, OSError): into.put(None)

class Server:
    def __init__(s, out):
        s.out = out
        s.documents = {}   # uri -> text
        s.found = {}       # checked uri -> {uri the errors are in: diagnostics}
        s.pending = set()

    def send(s, message):
        body = json.dumps({'jsonrpc': '2.0', **message}).encode()
        s.out.write(b'Content-Length: %d\r\n\r\n' % len(body) + body); s.out.flush()

    def unsaved(s):
        return {os.path.realpath(p): text for uri, text in s.documents.items() for p in [to_path(uri)] if p}

    def publish(s, uris):
        for uri in uris:
            all_of = [d for result in s.found.values() for d in result.get(uri, [])]
            unique = [d for i, d in enumerate(all_of) if d not in all_of[:i]]
            s.send({'method': 'textDocument/publishDiagnostics', 'params': {'uri': uri, 'diagnostics': unique}})

    def check(s, uri):
        """Checks one open file and returns the files whose errors may have changed."""
        path = to_path(uri)
        if not path or uri not in s.documents: return set()
        unsaved = s.unsaved()
        errors = run_check(path, unsaved)
        if errors is None: return set()
        open_as = {os.path.realpath(p): u for u in s.documents for p in [to_path(u)] if p}
        result = {}
        for e in errors:
            real = os.path.realpath(e['file'])
            target = open_as.get(real) or Path(real).as_uri()
            text = unsaved.get(real)
            if text is None:
                try: text = Path(real).read_text(encoding='utf-8-sig')
                except (OSError, UnicodeDecodeError): text = ''
            result.setdefault(target, []).append(diagnostic(e, text))
        old = s.found.get(uri, {})
        s.found[uri] = result
        return {uri, *old, *result}

    def changed(s, uri):
        """Checks this file again, and the open files that import it."""
        stem = os.path.splitext(os.path.basename(to_path(uri) or ''))[0]
        s.pending.add(uri)
        s.pending.update(u for u, text in s.documents.items() if re.search(rf'^[ \t]*import\s+"{re.escape(stem)}"', text, re.M))

    def handle(s, message):
        method, params, number = message.get('method'), message.get('params') or {}, message.get('id')
        uri = params.get('textDocument', {}).get('uri')
        result = None
        if method == 'initialize':
            result = {'capabilities': {'textDocumentSync': {'openClose': True, 'change': 1, 'save': True},
                                       'completionProvider': {'triggerCharacters': ['.']}},
                      'serverInfo': {'name': 'oxy lsp'}}
        elif method == 'textDocument/didOpen': s.documents[uri] = params['textDocument']['text']; s.changed(uri)
        elif method == 'textDocument/didChange': s.documents[uri] = params['contentChanges'][-1]['text']; s.changed(uri)
        elif method == 'textDocument/didSave': s.changed(uri)
        elif method == 'textDocument/didClose':
            s.changed(uri)
            s.documents.pop(uri, None)
            s.publish({uri, *s.found.pop(uri, {})})
        elif method == 'textDocument/completion':
            path = to_path(uri)
            at = params['position']
            result = completions(s.documents[uri], at['line'], at['character'], path, s.unsaved()) if path and uri in s.documents else []
        elif number is not None and method != 'shutdown':
            return s.send({'id': number, 'error': {'code': -32601, 'message': f'unsupported: {method}'}})
        if number is not None and method is not None: s.send({'id': number, 'result': result})

def serve():
    messages = queue.Queue()
    threading.Thread(target=read_messages, args=(open(sys.stdin.fileno(), 'rb', closefd=False), messages), daemon=True).start()   # not sys.stdin, which cannot be closed while read
    server = Server(sys.stdout.buffer)
    while True:
        try: message = messages.get(timeout=WAIT if server.pending else None)
        except queue.Empty:
            todo, server.pending = server.pending, set()
            # all checks first, so an importer's old errors are not sent again before it is rechecked
            server.publish(set().union(*[server.check(uri) for uri in sorted(todo)]))
            continue
        if message is None or message.get('method') == 'exit': return
        try: server.handle(message)
        except Exception as x:   # one bad request must not end the session
            print(f"oxy lsp: {type(x).__name__}: {x}", file=sys.stderr)
            if message.get('id') is not None: server.send({'id': message['id'], 'error': {'code': -32603, 'message': str(x)}})
