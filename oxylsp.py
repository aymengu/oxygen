"""oxy lsp: a small language server: errors while you type, completion, hover and go to definition.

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
        def check():
            gen = oxyc.Gen(*oxyc.load(path, files, unsaved))
            gen.folder, gen.checking = os.path.dirname(path) or '.', True
            gen.program()
        oxyc.deep(check)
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

def read(path):
    try: return Path(path).read_text(encoding='utf-8-sig')
    except (OSError, UnicodeDecodeError): return ''

def blank_comments(text):
    return re.sub(r'/\*.*?\*/', '', text, flags=re.S)

def import_specs(text):
    return re.findall(r'^[ \t]*import\s+"((?:\w+/)*\w+)"', text, re.M)

def module_file(path, name, unsaved):
    """The file that  import "name"  in path means, and its text. The file is None for a built-in module."""
    folder = os.path.dirname(path)
    # name is what follows the dot; the import may have been written "folder/name"
    own = blank_comments(unsaved.get(os.path.realpath(path)) or read(path))
    spec = next((s for s in import_specs(own) if s.rsplit('/', 1)[-1] == name), name)
    files = [os.path.join(folder, spec + '.og')]
    try:
        root = oxyc.oxypkg.find_root(folder)
        if root and name in oxyc.oxypkg.read(root)['lock']: files.append(os.path.join(root, oxyc.oxypkg.FOLDER, name, name + '.og'))
    except (OSError, ValueError, KeyError, oxyc.oxypkg.Fail): pass   # a broken oxy.json is reported by the check
    for file in files:
        source = unsaved.get(os.path.realpath(file))
        if source is None and os.path.isfile(file):
            try: source = Path(file).read_text(encoding='utf-8-sig')
            except (OSError, UnicodeDecodeError): source = ''
        if source is not None: return file, source
    return None, oxyc.MODULES.get(name, '')

# ---------- hover and go to definition ----------
def blank(text):
    """The text with comments and the words of strs turned into spaces, so every position stays where it was.
    What is inside { } in an f-string stays."""
    def spaces(part): return re.sub(r'[^\n]', ' ', part)
    def one(m):
        if not m[0].startswith('f"'): return spaces(m[0])
        return ''.join(part if part.startswith('{') and part != '{{' else spaces(part)
                       for part in re.split(r'(\{\{|\{[^{}]*\})', m[0]))
    return re.sub(r'(?:\bf)?"(?:\\.|[^"\\\n])*"|//[^\n]*|/\*.*?\*/', one, text, flags=re.S)

def top_level(code, name):
    """Where a file declares name: the offset, or None."""
    for pattern in (rf'^[ \t]*(?:fn|struct|enum)\s+({name})\b', rf'^[ \t]*extern\b[^\n]*?\b(?:fn|type)\s+({name})\b', rf'^let\s+({name})\b'):
        m = re.search(pattern, code, re.M)
        if m: return m.start(1)
    for e in re.finditer(r'^[ \t]*enum\s+\w+[^{\n]*\{([^}]*)\}', code, re.M):
        for v in re.finditer(r'(\w+)(?:\([^)]*\))?', e[1]):
            if v[1] == name: return e.start(1) + v.start(1)

def field_of(code, struct, name):
    m = re.search(rf'^[ \t]*struct\s+{struct}\b[^{{\n]*\{{([^}}]*)\}}', code, re.M)
    found = m and re.search(rf'\b({name})\s*:', m[1])
    return m.start(1) + found.start(1) if found else None

def local(code, name, end):
    """Where the function around the offset end declares name, the nearest one above."""
    starts = [m.start() for m in re.finditer(r'^[ \t]*fn\s+\w+', code[:end], re.M)]
    if not starts: return None
    patterns = (rf'\b(?:let|var)\s+(?:\w+\s*,\s*)*({name})\b', rf'\bfor\s+(?:\w+\s*,\s*)?({name})\b',
                rf'[(,]\s*(?:var\s+)?({name})\s*:', rf'\b[A-Z]\w*\([\w\s,]*?\b({name})\b[\w\s,]*\)\s*\{{')
    found = [m.start(1) for p in patterns for m in re.finditer(p, code[starts[-1]:end])]
    return starts[-1] + max(found) if found else None

def declaration(text, line, character, path, unsaved):
    """What the name at this position means: {file, line, start, end, text}, or None. file is None for a built-in module."""
    lines = text.split('\n')
    if line >= len(lines): return None
    code = blank(text)
    row = code.split('\n')[line]
    at = len(before(lines[line], character))
    word = next((m for m in re.finditer(r'[A-Za-z_]\w*', row) if m.start() <= at <= m.end()), None)
    if not word: return None
    name, head = word[0], row[:word.start()]
    end = sum(len(l) + 1 for l in lines[:line]) + len(row)
    imports = [s.rsplit('/', 1)[-1] for s in import_specs(text)]
    names = local_names(code[:end])
    owner = re.search(r'([\w\])]*)\.$', head)
    file, source, offset = path, text, None
    if owner:
        owner = owner[1]
        if owner in imports and owner not in names:
            file, source = module_file(path, owner, unsaved)
            offset = top_level(blank(source), name)
        else:
            enum = re.search(rf'^[ \t]*enum\s+{re.escape(owner)}\b', code, re.M) if owner else None
            kind = names.get(owner, '')
            if '.' in kind:
                where, kind = kind.split('.', 1)
                file, source = module_file(path, where, unsaved)
            if re.fullmatch(r'\w+', kind): offset = field_of(blank(source), kind, name)
            if offset is None:   # a variant after its enum, or a method call
                file, source = path, text
                offset = top_level(code, name) if enum or row[word.end():].lstrip().startswith('(') else None
    else:
        offset = None if row[word.end():].lstrip().startswith('(') else local(code, name, end)
        if offset is None: offset = top_level(code, name)
        if offset is None and name in imports:
            file, source = module_file(path, name, unsaved)
            if file: return {'file': file, 'line': 0, 'start': 0, 'end': 0, 'text': f'import "{name}"'}
    if offset is None: return None
    n = source.count('\n', 0, offset)
    rows = source.split('\n')
    first = rows[n].strip()
    if re.match(r'(struct|enum)\b.*\{', first) and '}' not in first:   # show the whole of it
        block = rows[n:next((i for i in range(n, len(rows)) if '}' in rows[i]), n) + 1]
        first = '\n'.join(r.rstrip() for r in block[:30])
    elif first.startswith('fn '): first = first.split('{')[0].rstrip()
    column = offset - (source.rfind('\n', 0, offset) + 1)
    start = units(rows[n][:column])
    return {'file': file, 'line': n, 'start': start, 'end': start + units(name), 'text': first}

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
    imports = [s.rsplit('/', 1)[-1] for s in import_specs('\n'.join(lines))]

    def module(name): return declarations(strip(module_file(path, name, unsaved)[1]))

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
        s.pending.update(u for u, text in s.documents.items() if re.search(rf'^[ \t]*import\s+"(?:\w+/)*{re.escape(stem)}"', text, re.M))

    def handle(s, message):
        method, params, number = message.get('method'), message.get('params') or {}, message.get('id')
        uri = params.get('textDocument', {}).get('uri')
        result = None
        if method == 'initialize':
            result = {'capabilities': {'textDocumentSync': {'openClose': True, 'change': 1, 'save': True},
                                       'completionProvider': {'triggerCharacters': ['.']},
                                       'hoverProvider': True, 'definitionProvider': True},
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
        elif method in ('textDocument/hover', 'textDocument/definition'):
            path = to_path(uri)
            at = params['position']
            d = declaration(s.documents[uri], at['line'], at['character'], path, s.unsaved()) if path and uri in s.documents else None
            if d and method == 'textDocument/hover': result = {'contents': {'kind': 'markdown', 'value': f"```oxygen\n{d['text']}\n```"}}
            elif d and d['file']:
                target = uri if d['file'] == path else next((u for u in s.documents if to_path(u) == d['file']), None) or Path(os.path.realpath(d['file'])).as_uri()
                result = {'uri': target, 'range': {'start': {'line': d['line'], 'character': d['start']}, 'end': {'line': d['line'], 'character': d['end']}}}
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
