#!/usr/bin/env python3
"""oxy - the Oxygen compiler (v0.4). Translates .og to C, then builds it with clang/gcc/zig."""
import bisect, math, threading
import difflib, gc, os, re, shutil, subprocess, sys, tempfile, hashlib, platform
import oxypkg

class Err(Exception):
    def __init__(self, line, msg): self.line, self.msg = line, msg
class Errors(Exception):
    """Type errors from several functions."""
    def __init__(s, found): s.found = found
MAX_ERRORS = 10   # in one run

# ---------- lexer ----------
TOKEN = re.compile(r'''(?P<ws>[ \t\r]+|//[^\n]*)|(?P<nl>\n)
 |(?P<float>\d[\d_]*\.\d[\d_]*(?:[eE][+-]?\d+)?|\d[\d_]*[eE][+-]?\d+)|(?P<int>0[xX][0-9a-fA-F][0-9a-fA-F_]*|0[bB][01][01_]*|\d[\d_]*)|(?P<str>"(?:\\[ntr"\\]|[^"\\\n])*")
 |(?P<name>[A-Za-z_]\w*)
 |(?P<char>'(?:\\[ntr'"\\]|[^'\\\n\x80-\U0010ffff])')
 |(?P<op>->|\.\.|<<=|>>=|<<|>>|&&|\|\||&=|\|=|\^=|==|!=|<=|>=|\+=|-=|\*=|/=|%=|[-+*/%<>=(){}\[\],:;.&|^~])''', re.X | re.A)
STRING = re.compile(r""""(?:\\.|[^"\\])*"|'(?:\\.|[^'\\\n])'""")   # a str or a character, whose braces do not count
PLAIN = re.compile(r'''"(?:\\[ntr"\\]|[^"\\\n])*"''')   # a str token

class FString:
    """An f"..." token. Braces inside it can nest to any depth, which a regular expression cannot follow."""
    lastgroup = 'fstr'
    def __init__(s, src, start, end): s.text, s.stop = src[start:end], end
    def group(s): return s.text
    def end(s): return s.stop

def token(src, pos):
    """The token at pos, or None. A f"..." that is not well formed is read as TOKEN reads it, which gives the error."""
    if src.startswith('f"', pos):
        i, depth = pos + 2, 0
        while i < len(src) and src[i] != '\n':
            c = src[i]
            if depth:
                if c == "'":
                    one = TOKEN.match(src, i)
                    if not one or one.lastgroup != 'char': break
                    i = one.end(); continue
                if c == '"':
                    quoted = PLAIN.match(src, i)
                    if not quoted: break
                    i = quoted.end(); continue
                depth += {'{': 1, '}': -1}.get(c, 0)
            elif c == '"': return FString(src, pos, i + 1)
            elif c == '\\':
                if src[i+1:i+2] not in ('n', 't', 'r', '"', '\\'): break
                i += 1
            elif src.startswith('{{', i): i += 1
            elif c == '{': depth = 1
            i += 1
    return TOKEN.match(src, pos)
KEYWORDS = {'fn','let','var','if','else','while','for','in','return','struct','break','continue','and','or','not','true','false','parallel','enum','match','try'}
CONTINUES = {'+','-','*','/','%','=','==','!=','<','>','<=','>=','+=','-=','*=','/=','%=','&','|','^','~','<<','>>','&=','|=','^=','<<=','>>=',',','and','or','not','in','(','[','{','.','->'}

SPAN = 1_000_000   # a line is file number * SPAN + line in that file; file 0 is the one being compiled

class Pos(int):
    """A line number that also remembers the column, so an error can point at the spot. It counts as the line."""
    def __new__(cls, line, col):
        p = int.__new__(cls, line); p.col = col   # one per token, so no super()
        return p

def lex(src, start=1, at=None):
    """at: the position to give every token, for the code inside {} in an f-string."""
    out, pos, line, depth = [], 0, start, []
    first = 0   # where this line starts; searching back for it at every token is slow on long lines
    match, end_of_src = TOKEN.match, len(src)
    def here(): return at if at is not None else Pos(line, pos - first + 1)
    def newline():
        if (not depth or depth[-1] == '{') and out and out[-1][1] not in CONTINUES and out[-1][0] != 'nl':
            out.append(('nl', '\n', here()))
    while pos < end_of_src:
        c = src[pos]
        if c == '/' and src.startswith('/*', pos):
            end = src.find('*/', pos + 2)
            if end < 0: raise Err(here(), "the comment is not closed: add */")
            rows = src.count('\n', pos, end)
            if rows:
                newline()
                first = src.rfind('\n', pos, end) + 1
            pos, line = end + 2, line + rows
            continue
        m = token(src, pos) if c == 'f' else match(src, pos)
        if not m:
            hint = {'!': "write 'not', not '!'",
                    "'": "strings use double quotes; '...' is one ASCII character", '#': 'comments start with //', '?': "there is no '?': write  if x > 0 { 1 } else { 2 }",
                    '"': 'the string is not closed, or has an escape other than \\n \\t \\r \\" \\\\'}.get(c)
            if c == '!' and out and out[-1][1] in ('println', 'print', 'format', 'vec', 'panic', 'assert'):
                hint = 'there are no macros, so no \'!\': use print(...), f"...", [a, b] or assert(cond, message)'
            raise Err(here(), f"unexpected character {c!r}" + (f": {hint}" if hint else ""))
        k, v = m.lastgroup, m.group()
        if k == 'nl':
            newline(); line += 1; pos = first = m.end()
            continue
        where, pos = here(), m.end()
        if k == 'char':   # 'a' is the byte number of that character, the same value as s[i]
            c = v[1:-1]
            k, v = 'int', str(ord({'n': '\n', 't': '\t', 'r': '\r'}.get(c[1:], c[-1]) if c[0] == '\\' else c))
        if k == 'ws':
            if '//' not in v: continue
            if (re.fullmatch(r'[ \t\r]*//[ \t]*\d+[ \t\r]*', v) and out and (out[-1][0] in ('name', 'int') or out[-1][1] in (')', ']'))):
                raise Err(where, "'//' starts a comment; to divide ints write  a / b, or add words if this is a comment")
            if depth and depth[-1] in ('(', '[') and out and (out[-1][0] in ('name', 'int') or out[-1][1] in (')', ']')):
                rest = v.split('//', 1)[1]
                after = re.sub(r'(?:\s|//[^\n]*|/\*.*?\*/)+', ' ', src[pos:pos + 500], flags=re.S).lstrip()
                if (rest.count(')') + rest.count(']') > rest.count('(') + rest.count('[')
                        and not re.match(r'[)\],.+\-*/%<>=!&|^]|and\b|or\b|not\b|in\b', after)):
                    raise Err(where, "'//' starts a comment, so the closing bracket after it is ignored; to divide ints write  a / b")
            continue
        if k == 'name' and v in KEYWORDS: k = 'kw'
        if v == ';': k = 'nl'
        if v in ('&&', '||'): raise Err(where, f"there is no '{v}': write '{'and' if v == '&&' else 'or'}', not '{v}'")
        if v in ('(', '[', '{'): depth.append(v)
        if v in (')', ']', '}') and depth: depth.pop()
        out.append((k, v, where))
    out += [('nl', '\n', here()), ('eof', '', here())]
    return out

# ---------- formatter ----------
def indent_source(src):
    """src with each line indented by the brackets around it, and no spaces at line ends. Nothing inside a line changes."""
    out, stack, comment, last = [], [], False, None   # stack: (bracket, line it opened on); last: the last token of code
    for number, line in enumerate(src.split('\n')):
        line = line.rstrip('\r')
        inside, text = comment, line.strip(' \t')
        tokens, pos = [], 0
        while pos < len(line):
            if comment:
                end = line.find('*/', pos)
                if end < 0: break
                comment, pos = False, end + 2
            elif line.startswith('/*', pos): comment, pos = True, pos + 2
            else:
                m = token(line, pos)
                if not m: raise Err(Pos(number + 1, pos + 1), f"unexpected character {line[pos]!r}")
                pos = m.end()
                if m.lastgroup != 'ws': tokens.append(m.group())
        closing = 0   # closers at the start of the line belong to the line that opened them
        while closing < len(tokens) and tokens[closing] in (')', ']', '}'): closing += 1
        for _ in range(closing):
            if not stack: raise Err(number + 1, f"there is nothing for this '{tokens[0]}' to close")
            stack.pop()
        depth = len({opened for _, opened in stack})   # brackets opened on one line indent once
        if last in CONTINUES and last not in ('(', '[', '{', ',') and (not stack or stack[-1][0] == '{') and not closing: depth += 1
        for t in tokens[closing:]:
            if t in ('(', '[', '{'): stack.append((t, number))
            elif t in (')', ']', '}'):
                if not stack: raise Err(number + 1, f"there is nothing for this '{t}' to close")
                stack.pop()
        if tokens: last = tokens[-1]
        out.append(line if inside else '    ' * depth + text if text else '')   # the inside of a /* */ stays as it is
    if stack: raise Err(stack[-1][1] + 1, f"this '{stack[-1][0]}' is never closed")
    while out and not out[-1]: out.pop()
    return ''.join(line + '\n' for line in out)

def fmt(paths, check):
    """oxy fmt: rewrites each file, or with --check only says which ones would change."""
    status = 0
    for path in paths:
        try:
            with open(path, 'rb') as f: raw = f.read()
            src = raw.decode('utf-8-sig')
            plain = src.replace('\r\n', '\n')
            tokens = [t[:2] for t in lex(plain)]
            done = indent_source(plain)
            if [t[:2] for t in lex(done)] != tokens: raise Err(1, "formatting would change the program, so the file was left alone (this is an oxy bug)")
            if '\r\n' in src: done = done.replace('\n', '\r\n')
            new = (b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'') + done.encode('utf-8')
            if new == raw: continue
            if check: print(f"{path}: not formatted"); status = 1; continue
            real = os.path.realpath(path)
            with tempfile.NamedTemporaryFile(dir=os.path.dirname(real), delete=False) as f: f.write(new)
            shutil.copymode(real, f.name); os.replace(f.name, real)   # never leaves a half-written file
            print(f"formatted {path}")
        except (OSError, UnicodeDecodeError) as x: print(f"oxy: {path}: {x}", file=sys.stderr); status = 1
        except Err as x: print(f"{path}:{int(x.line)}: error: {x.msg}", file=sys.stderr); status = 1
    return status

# ---------- parser ----------
# bit operators bind tighter than comparisons, so  x & 1 == 0  means  (x & 1) == 0
PREC = {'or':1,'and':2,'in':4,'==':4,'!=':4,'<':4,'>':4,'<=':4,'>=':4,'|':5,'^':6,'&':7,'<<':8,'>>':8,'+':9,'-':9,'*':10,'/':10,'%':10}
BITS = ('&', '|', '^', '<<', '>>')

class Map(str):
    """The type {key: value}. It is a str (its own name), so it is never mistaken for an array or list tuple."""
    def __new__(cls, key, val):
        m = super().__new__(cls, f"{{{tname(key)}: {tname(val)}}}"); m.key, m.val = key, val
        return m

def is_map(t): return isinstance(t, Map)
class Set(Map):
    """The type {key}. It is a map whose values are never seen, so it uses the same code."""
    def __new__(cls, key):
        m = str.__new__(cls, f"{{{tname(key)}}}"); m.key, m.val = key, 'bool'
        return m

def is_set(t): return isinstance(t, Set)
class App(str):
    """A generic struct with its type parameters filled in, such as Stack[int]."""
    def __new__(cls, base, args):
        t = super().__new__(cls, f"{base}[{', '.join(map(tname, args))}]")
        t.base, t.args = base, args
        return t
class Structs(dict):
    """The structs by name. Stack[int] is made from the template Stack the first time it is looked up."""
    def __init__(s, entries, templates): super().__init__(entries); s.templates = templates
    def __contains__(s, t):
        return dict.__contains__(s, t) or (isinstance(t, App) and t.base in s.templates and len(t.args) == len(s.templates[t.base][0]))
    def __missing__(s, t):
        if t not in s: raise KeyError(t)
        names, fields, line = s.templates[t.base]
        if len(t) > 200: raise Err(line, f"'{t.base}' needs ever larger types: it holds itself with a different type")
        s[t] = entry = ([(f, substitute(ft, dict(zip(names, t.args)))) for f, ft in fields], line)
        return entry
class Enums(dict):
    """The enums by name. Option[int] is made from the template Option the first time it is looked up."""
    def __init__(s, entries, templates): super().__init__(entries); s.templates = templates
    def __contains__(s, t):
        return dict.__contains__(s, t) or (isinstance(t, App) and t.base in s.templates and len(t.args) == len(s.templates[t.base][0]))
    def __missing__(s, t):
        if t not in s: raise KeyError(t)
        names, variants, line = s.templates[t.base]
        if len(t) > 200: raise Err(line, f"'{t.base}' needs ever larger types: it holds itself with a different type")
        bound = dict(zip(names, t.args))
        s[t] = entry = ([(v, [substitute(x, bound) for x in types]) for v, types in variants], line)
        return entry
class Func(str):
    """The type of a function passed to a parameter, written fn(int) -> int."""
    def __new__(cls, args, ret):
        t = super().__new__(cls, f"fn({', '.join(map(tname, args))})" + (f" -> {tname(ret)}" if ret is not None else ''))
        t.args, t.ret = args, ret
        return t
class Stored(Func):
    """A function value that uses no local variables: one of your own functions, so it can be kept. It has the
    same type as any other function value; only the places that keep one ask for it. Struct fields, and a let
    that holds your function or reads such a field, have it. A parameter never does, since it may hold an
    anonymous function, and nor does a var, since a parameter can be assigned to it."""

class Built(str):
    """A call that means the built-in although the program has a function of that name."""

# the first value each of these built-ins takes: m = map, s = set, l = list or array, t = str
ACTS_ON = {**dict.fromkeys(['get', 'set', 'values'], 'm'), **dict.fromkeys(['has', 'del', 'keys'], 'ms'), 'add': 's', 'clear': 'lms', **dict.fromkeys(['insert', 'remove', 'extend', 'sort', 'sort_by', 'reverse', 'sum', 'min', 'max', 'join', 'map', 'filter', 'any', 'all'], 'l'),
           **dict.fromkeys(['find', 'contains', 'count'], 'lt'), **dict.fromkeys(['replace', 'lines', 'starts_with', 'ends_with', 'trim', 'lower', 'upper'], 't')}

class Method(str):
    """The name in x.f(a). It is f(x, a), unless x is a struct with a function field f."""
class Several(str):
    """The type of a function that returns several values, such as (int, str). It is a struct named like that."""
    def __new__(cls, items):
        t = super().__new__(cls, '(' + ', '.join(map(tname, items)) + ')')
        t.items = items
        return t

def declared_enums(toks):
    """Each enum declared in these tokens with its variant names, so that Color.Red can be read as Red.
    An enum whose name is also used for a variable, parameter or field is left out."""
    text = [t[1] for t in toks]
    found = {}
    for i, t in enumerate(text[:-1]):
        if t != 'enum': continue
        name, j, depth, variants = text[i+1], i + 2, 0, []
        while j < len(text) - 1 and text[j] != '{': j += 1   # past any [T]
        while j < len(text) - 1:
            if text[j] in ('{', '(', '['): depth += 1
            elif text[j] in ('}', ')', ']'): depth -= 1
            if depth == 0: break
            if depth == 1 and toks[j][0] == 'name': variants.append(text[j])
            j += 1
        found[name] = variants
    for i, t in enumerate(text[1:-1], 1):
        if t in found and (text[i-1] in ('let', 'var', 'for') or text[i+1] in ('in', ':') and text[i+2:i+3] != [':']): del found[t]
    return found

def int_value(text): return int(text.replace('_', ''), {'0x': 16, '0b': 2}.get(text[:2].lower(), 10))

def nvalues(n): return f"{n} value{'' if n == 1 else 's'}"

class Parser:
    def __init__(s, toks, load=None): s.lambdas, s.load, s.t, s.i, s.var_params, s.enums, s.consts, s.imports, s.shared, s.generics, s.templates, s.handles, s.enum_templates = {}, load, toks, 0, {}, {}, {}, {}, set(), {}, {}, {}, {}; s.own_variants = declared_enums(toks) if toks else {}   # generics: function -> type parameters; templates: generic structs; handles: names for C types
    def peek(s): return s.t[s.i][1]
    def kind(s): return s.t[s.i][0]
    def line(s): return s.t[s.i][2]
    def next(s): s.i += 1; return s.t[s.i-1][1]
    def eat(s, v):
        if s.peek() == v: s.i += 1; return True
        return False
    def need(s, v):
        if not s.eat(v):
            hint = ": use '==' to compare; '=' assigns" if v == '{' and s.peek() == '=' else ''
            if v == '=' and s.peek() in ('[', '<'): hint = ': a list type is written [int]'
            if v == ')' and s.peek() == ',': hint = ': there are no tuples; use a struct'
            if v in (',', ')') and s.peek() == 'if': hint = ': to choose a value write  if x > 0 { 1 } else { 2 }'
            if s.peek() == '=' and s.t[s.i+1][1] == '>': hint = ": there is no '=>'; write  fn(x: int) -> int { return x * 2 }"
            if v == '{' and s.peek() == ':': hint = ": a block is written with { }, not ':'"
            if v == ':' and s.peek() in (',', ')'): hint = ': give it a type, as in  a: int'
            if v == ']' and s.peek() == 'for': hint = ': there are no list comprehensions; use map() or filter(), or push in a for loop'
            if s.t[s.i-1][1] == 'lambda': hint = ": there is no 'lambda'; write  fn(x) { return x * 2 }"
            if s.peek() == '?': hint = ": there is no '?'; write  if x > 0 { 1 } else { 2 }"
            if s.peek() == 'as' and v != 'as': hint = ": there is no 'as': write float(x) or int(x)"
            if v == '{' and s.t[s.i-1][1] == ')' and s.kind() == 'name': hint = ": write '->' before the return type"
            raise Err(s.line(), f"expected '{v}', found {s.peek()!r}" + hint)
    def name(s):
        if s.kind() != 'name':
            twice = [t[1] for t in s.t[max(s.i - 2, 0):s.i + 1]]
            hint = ''
            if twice[1:] == ['+', '+']: hint = ": there is no '++'; write x += 1"
            if twice[:2] == ['-', '-']: hint = ": there is no '--'; write x -= 1"
            if twice[1:] == ['*', '*']: hint = ": there is no '**'; write pow(a, b)"
            if s.peek() == '|': hint = ": there is no '|x|'; write  fn(x: int) -> int { return x * 2 }"
            if s.peek() == '(' and s.t[s.i-1][1] in ('let', 'var', 'for'): hint = ": there are no tuples; write  let a, b = 1, 2  without brackets"
            if s.peek() == '&': hint = ": there is no '&'; values are passed without it, and 'var' before a parameter lets the function change the caller's variable"
            if s.peek() == 'let' and s.t[s.i-1][1] == 'while': hint = ": there is no 'while let'; use 'while true' with a match, and 'break'"
            if s.peek() == 'let' and s.t[s.i-1][1] == 'if': hint = ": there is no 'if let'; use match"
            raise Err(s.line(), f"expected a name, found {s.peek()!r}" + hint)
        return s.next()
    def habit(s, word):
        """A hint for a line that starts the way another language would."""
        if s.peek() == ':':
            s.i += 1; declares = s.peek() == '='; s.i -= 1
            return f": there is no ':='; write  var {word} = ..." if declares else f": declare it with  let {word}: type = ...  or  var"
        if word == 'print' and s.kind() in ('str', 'fstr', 'int', 'float', 'name'): return ': print needs brackets, as in print("hi")'
        hint = {'def': "a function starts with 'fn' and goes outside other functions", 'const': "there is no 'const': write  let NAME = ...", 'mut': "there is no 'mut': write  var x = ...",
                'switch': "there is no 'switch': use match", 'loop': "there is no 'loop': write  while true", 'try': "there are no exceptions: put 'try' before a call that returns a Result, or use match"}.get(word)
        if word in ('int', 'float', 'str', 'bool', 'string', 'char', 'double', 'auto') and s.kind() == 'name':
            hint = f"a type goes after the name: write  let {s.peek()} = ...  or  var"
        return f": {hint}" if hint else ''
    def variant_name(s):
        """A name in an expression or a match arm. Color.Red is another way to write Red."""
        line, n = s.line(), s.name()
        have = s.own_variants.get(n)
        if have is None or n in s.imports: return n
        if s.peek() == ':' and s.t[s.i+1][1] == ':': raise Err(line, f"there is no '::': write  {n}.Name")
        if s.peek() != '.' or s.t[s.i+1][0] != 'name': return n
        s.next(); v = s.next()
        if v not in have: raise Err(line, f"enum {n} has no variant '{v}'" + did_you_mean(v, have))
        return v
    def range_dots(s):
        s.need('..')
        if s.peek() == '=': raise Err(s.line(), "there is no '..=': the end is never included, so write  0..n+1")
    def skip(s):
        while s.kind() == 'nl': s.i += 1

    def program(s):
        structs, fns = {}, {}
        s.skip()
        while s.kind() != 'eof':
            line = s.line()
            if s.peek() == 'import':
                s.next()
                if structs or fns or s.enums or any('.' not in c for c in s.consts): raise Err(line, "put every 'import' at the top of the file")
                if s.kind() != 'str' or not re.fullmatch(r'"(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*"', s.peek()):
                    raise Err(line, 'write import "name" to load name.og, or import "folder/name" for a file in a folder (no ".." or ".og")')
                spec = s.next()[1:-1]
                name = spec.rsplit('/', 1)[-1]   # import "game/board" is used as board.thing
                s.imports[name] = line
                consts, variants = s.load(spec, line)   # read now: constants below can use them
                for c, entry in consts.items(): s.consts[f"{name}.{c}"] = entry
                s.shared.update(f"{name}.{v}" for v in variants)
            elif s.eat('let'):
                n = s.name()
                ty = s.type() if s.eat(':') else None
                s.need('=')
                value = s.expr()
                value = s.fold(as_float(value) if ty == 'float' else value)
                if n in s.consts: raise Err(line, f"constant '{n}' is defined twice")
                if ty is not None and ty != value[0]: raise Err(line, f"'{n}': expected {tname(ty)}, got {value[0]}")
                if s.peek() != '}' and s.kind() not in ('nl', 'eof'): raise Err(s.line(), f"unexpected {s.peek()!r}")
                s.consts[n] = (*value, line)
            elif s.eat('struct'):
                n = s.name(); names = []
                if s.eat('['):
                    names = [s.name()]
                    while s.eat(','): names.append(s.name())
                    s.need(']')
                    if len(set(names)) != len(names): raise Err(line, f"'{n}' names a type parameter twice")
                s.need('{'); s.skip(); fields = Fields(); fields.defaults = {}
                while not s.eat('}'):
                    f = s.name(); s.need(':'); t = s.param_type()
                    fields.append((f, Stored(t.args, t.ret) if isinstance(t, Func) else t))
                    if s.eat('='): fields.defaults[f] = s.expr()
                    s.eat(','); s.skip()
                if n in structs or n in s.templates: raise Err(line, f"struct '{n}' is defined twice")
                if not fields: raise Err(line, f"struct '{n}' is empty: it needs at least one field")
                have = [f for f, _ in fields]
                for f in have:
                    if have.count(f) > 1: raise Err(line, f"struct '{n}' has the field '{f}' twice")
                if names and any(isinstance(t, Func) for _, t in fields): raise Err(line, f"'{n}': a generic struct cannot have a function field yet")
                for f, t in fields:
                    if isinstance(t, Func) and f in BUILTINS | MORE_BUILTINS | set(HELPERS) | {'del', 'get', 'has', 'set', 'sort', 'key_text', 'mouse_x', 'mouse_y'}: raise Err(line, f"'{f}' is a built-in function: give the function field another name")
                if names: s.templates[n] = (names, fields, line)
                else: structs[n] = (fields, line)
            elif s.eat('enum'):
                n = s.name(); names = []
                if s.eat('['):
                    names = [s.name()]
                    while s.eat(','): names.append(s.name())
                    s.need(']')
                    if len(set(names)) != len(names): raise Err(line, f"'{n}' names a type parameter twice")
                s.need('{'); s.skip(); variants = []
                while not s.eat('}'):
                    v = s.name(); types = []
                    if s.eat('('):
                        while not s.eat(')'):
                            types.append(s.type())
                            if s.peek() != ')': s.need(',')
                    variants.append((v, types)); s.eat(','); s.skip()
                if n in s.enums or n in s.enum_templates: raise Err(line, f"enum '{n}' is defined twice")
                if not variants: raise Err(line, f"enum '{n}' is empty: it needs at least one variant")
                if names: s.enum_templates[n] = (names, variants, line)
                else: s.enums[n] = (variants, line)
            elif s.eat('extern'):   # a C function:  extern "math.h" fn hypot(x: float, y: float) -> float
                if s.kind() != 'str' or not re.fullmatch(r'"[\w+-]+(?:[./][\w+-]+)*"', s.peek()) or not s.peek().endswith('.h"'):
                    raise Err(line, 'name the C header first, as in  extern "math.h" fn hypot(x: float, y: float) -> float')
                header, lib = s.next()[1:-1], None
                if s.peek() == 'link':
                    s.next()
                    if s.kind() != 'str' or not re.fullmatch(r'"\w[\w.+-]*"', s.peek()): raise Err(line, 'write the library name after link, as in  link "z"')
                    lib = s.next()[1:-1]
                if s.peek() == 'type':
                    s.next(); n = s.name(); s.need('=')
                    if lib or s.kind() != 'str' or not re.fullmatch(r'"[A-Za-z_]\w*(?: +[A-Za-z_]\w*)*(?: *\*)*"', s.peek()):
                        raise Err(line, 'write the C type in quotes, as in  extern "stdio.h" type File = "FILE *"')
                    if n in s.handles or n in structs or n in s.templates: raise Err(line, f"'{n}' is defined twice")
                    s.handles[n] = (header, s.next()[1:-1], line)
                else:
                    s.need('fn'); n = s.name(); s.need('('); params = []
                    while not s.eat(')'):
                        p = s.name(); s.need(':'); params.append((p, s.type()))
                        if s.peek() != ')': s.need(',')
                    ret = s.type() if s.eat('->') else None
                    if n in fns: raise Err(line, f"function '{n}' is defined twice")
                    fns[n] = (params, ret, [('extern', line, header, lib, n)], line); s.var_params[n] = set()
            elif s.eat('fn'):
                n = s.name()
                if s.eat('['):
                    names = [s.name()]
                    while s.eat(','): names.append(s.name())
                    s.need(']')
                    if len(set(names)) != len(names): raise Err(line, f"'{n}' names a type parameter twice")
                    s.generics[n] = names
                s.need('('); params = []; changes = set()
                while not s.eat(')'):
                    if s.eat('var'): changes.add(len(params))
                    p = s.name(); s.need(':'); params.append((p, s.param_type()))
                    if s.peek() != ')': s.need(',')
                ret = s.result_type() if s.eat('->') else None
                if n in fns: raise Err(line, f"function '{n}' is defined twice")
                fns[n] = (params, ret, s.block(), line); s.var_params[n] = changes
            else:
                hint = ": a function starts with 'fn'" if s.peek() in ('def', 'func', 'function') else ''
                if s.peek() == 'var': hint = ": there are no global variables; 'let' makes a constant"
                if s.peek() == 'const': hint = ": write 'let' to make a constant"
                if s.peek() in ('class', 'impl'): hint = ": there are no classes; use 'struct', and write fn f(x: Name) to call x.f()"
                raise Err(line, "only 'fn', 'struct', 'enum', 'let' and 'extern' are allowed at top level" + hint)
            s.skip()
        fns.update(s.lambdas)
        return structs, fns

    def fold(s, e):
        """The (type, value) of a constant expression, worked out while compiling."""
        k, line = e[0], e[1]
        if k == 'int': t, v = 'int', e[2]
        elif k == 'float': t, v = 'float', float(e[2])
        elif k == 'str': t, v = 'str', e[2]
        elif k == 'bool': t, v = 'bool', e[2]
        elif k == 'var' and e[2] in s.consts: return s.consts[e[2]][:2]
        elif k == 'neg':
            if e[2][0] == 'int': t, v = 'int', -e[2][2]   # before the range check, for the smallest int
            else:
                t, v = s.fold(e[2])
                if t not in ('int', 'float'): raise Err(line, f"'-' does not work on {t}")
                v = -v
        elif k == 'not':
            t, v = s.fold(e[2])
            if t != 'bool': raise Err(line, f"'not': expected bool, got {t}")
            v = 'false' if v == 'true' else 'true'
        elif k == 'flip':
            t, v = s.fold(e[2])
            if t != 'int': raise Err(line, f"'~' needs an int, got {t}")
            v = ~v
        elif k == 'bin':
            op, (t, a), (tb, b) = e[2], s.fold(e[3]), s.fold(e[4])
            if t == 'float' and tb == 'int' and int_literal(e[4]): tb, b = 'float', float(b)
            if tb == 'float' and t == 'int' and int_literal(e[3]): t, a = 'float', float(a)
            if t != tb: raise Err(line, f"'{op}' needs matching types, got {t} and {tb}")
            if t == 'int' and op in BITS:
                if op in ('<<', '>>') and not 0 <= b <= 63: raise Err(line, "shift must be 0 to 63 in a constant")
                v = a & b if op == '&' else a | b if op == '|' else a ^ b if op == '^' else a >> b if op == '>>' else ((a << b) + 2**63) % 2**64 - 2**63
            elif t == 'str' and op == '+': v = a[:-1] + b[1:]
            elif t not in ('int', 'float') or op not in ('+', '-', '*', '/', '%'):
                raise Err(line, f"'{op}' on {t} is not allowed in a constant")
            elif op in ('/', '%'):
                if b == 0: raise Err(line, "division by zero in a constant")
                if t == 'float': v = a / b if op == '/' else math.fmod(a, b)
                else:   # towards zero, like at run time
                    q = abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)
                    if q == 2**63: raise Err(line, "integer overflow in a constant")
                    v = q if op == '/' else a - b * q
            else: v = a + b if op == '+' else a - b if op == '-' else a * b
        else: raise Err(line, "a constant can only use numbers, strings, true, false and constants above it")
        if t == 'int' and not -2**63 <= v < 2**63: raise Err(line, "integer is too large" if k in ('int', 'neg') else "integer overflow in a constant")
        if t == 'float' and not -1.7976931348623157e308 <= v <= 1.7976931348623157e308: raise Err(line, "float is too large for a constant")
        return t, v

    def size(s):
        """An array size or repeat count: a number, or an int constant defined above."""
        if s.kind() == 'int': return int_value(s.next())
        if s.kind() != 'name': return None
        n, used = s.peek(), 1
        if n in s.imports and s.t[s.i+1][1] == '.': n, used = f"{n}.{s.t[s.i+2][1]}", 3
        c = s.consts.get(n)
        if not c or c[0] != 'int': return None
        s.i += used; return c[1]

    def type(s):
        if s.peek() == 'fn': raise Err(s.line(), "a function type such as fn(int) -> int can only be the type of a parameter or a struct field")
        if s.eat('{'):
            k = s.type()
            if s.eat('}'): return Set(k)
            s.need(':'); v = s.type(); s.need('}')
            return Map(k, v)
        if s.eat('['):
            e = s.type()
            if s.eat(']'): return ('list', e)
            if not s.eat(';') and s.peek() != '\n': raise Err(s.line(), "array type is [type; size]")
            n = s.size()
            if n is None: raise Err(s.line(), "array size must be a number or an int constant defined above")
            s.need(']')
            return ('arr', e, n)
        if s.peek() == '(': raise Err(s.line(), "there are no tuple types: declare a struct, such as  struct Pair { a: int, b: str }")
        n = s.name()
        if n in s.imports and s.eat('.'): n += '.' + s.name()   # a struct of an imported file
        if s.peek() == '[' and s.t[s.i+1][1] != ']':   # int[] is left for the message about [int]
            s.next()
            args = [s.type()]
            while s.eat(','): args.append(s.type())
            s.need(']')
            return App(n, args)
        return n

    def param_type(s):
        if not s.eat('fn'): return s.type()
        s.need('('); args = []
        while not s.eat(')'):
            args.append(s.type())
            if s.peek() != ')': s.need(',')
        return Func(args, s.type() if s.eat('->') else None)

    def result_type(s):
        line = s.line()
        if not s.eat('('): return s.type()
        items = [s.type()]
        while s.eat(','): items.append(s.type())
        s.need(')')
        if len(items) < 2: raise Err(line, "write one return type without ( )")
        return Several(items)

    def block(s):
        opened = s.line(); s.need('{'); s.skip(); body = []
        while not s.eat('}'):
            if s.kind() == 'eof': raise Err(opened, "this '{' is never closed: add '}'")
            body.append(s.stmt())
            # after the '}' of an if, a loop or a match, the next statement may follow on the same line
            closed = s.t[s.i-1][1] == '}' and s.peek() not in ('elif', 'elsif') and body[-1][0] in ('if', 'match', 'while', 'for', 'each', 'step', 'parallel')
            if s.peek() != '}' and s.kind() != 'nl' and not closed:
                hint = ": write 'else if'" if s.peek() in ('elif', 'elsif') else ''
                if s.peek() == '{' and [x[1] for x in s.t[s.i+2:s.i+3]] == [':']: hint = ': a struct is built with its values in order, like  Point(1, 2)'
                if s.peek() == 'as': hint = ": there is no 'as': write float(x) or int(x)"
                if s.t[s.i-1][1] == 'lambda': hint = ": there is no 'lambda'; write  fn(x) { return x * 2 }"
                raise Err(s.line(), f"unexpected {s.peek()!r}" + hint)
            s.skip()
        return body

    def stmt(s):
        line = s.line()
        if s.peek() in ('let', 'var'):
            mut = s.next() == 'var'
            if s.peek() == 'mut' and s.t[s.i+1][0] == 'name': raise Err(line, "there is no 'mut': write  var x = ...  for a value that can change")
            n = s.name()
            if s.peek() == ',':   # let q, r = divmod(7, 2)
                names = [n]
                while s.eat(','): names.append(s.name())
                s.need('=')
                values = [s.expr()]
                while s.eat(','): values.append(s.expr())
                if len(values) == 1: return ('unpack', line, names, mut, values[0])
                if len(values) != len(names): raise Err(line, f"the left side has {len(names)} names, but the right side has {len(values)}")
                return ('lets', line, names, mut, values)
            ty = s.type() if s.eat(':') else None
            s.need('=')
            return ('let', line, n, mut, ty, s.expr())
        if s.eat('if'): return s.if_(line)
        if s.eat('match'): return s.match_(line)
        if s.eat('while'): c = s.expr(); return ('while', line, c, s.block())
        if s.eat('for'):
            if s.peek() == '(': raise Err(line, "'for' takes no brackets: write  for i in 0..n")
            if s.peek() == 'let': raise Err(line, "write  for x in xs, without 'let'; to change the items, write  for var x in xs")
            changes = s.eat('var')
            n = s.name(); second = None
            if s.eat(','):   # for i, x in xs: 'var' may stand before i or before x
                changes = s.eat('var') or changes
                second = s.name()
            if changes: second, n = (second and n), Changing(second or n)
            s.need('in'); a = s.expr()
            if changes and s.peek() == '..': raise Err(line, "'var' is for changing the items of a list or array: write  for i in 0..n")
            if not s.eat('..'):   # for x in xs; for i, x in xs; for k, v in m
                if changes: return ('each', line, n, a, s.block(), second)
                return ('each', line, second or n, a, s.block(), n if second else None)
            if second: raise Err(line, "a range gives one value: write  for i in 0..n")
            if s.peek() == '=': raise Err(line, "there is no '..=': the end is never included, so write  0..n+1")
            b = s.expr()
            if s.peek() == 'step':
                s.next(); step = s.expr()
                return ('step', line, n, a, b, step, s.block())
            return ('for', line, n, a, b, s.block())
        if s.eat('parallel'):
            s.need('for'); n = s.name(); s.need('in'); a = s.expr(); s.range_dots(); b = s.expr(); sums = []
            if s.peek() == 'sum':
                s.next(); sums.append(s.name())
                while s.eat(','): sums.append(s.name())
            return ('parallel', line, n, a, b, sums, s.block())
        if s.eat('return'):
            if s.kind() == 'nl' or s.peek() == '}': return ('return', line, None)
            values = [s.expr()]
            while s.eat(','): values.append(s.expr())
            return ('return', line, values[0] if len(values) == 1 else ('several', line, values))
        if s.peek() in ('break', 'continue'): return (s.next(), line)
        if s.peek() == 'else': raise Err(line, "this 'else' has no 'if': write it right after the '}' of an 'if'")
        e = s.expr()
        if s.peek() == ',':   # a, b = b, a
            targets, values = [e], []
            while s.eat(','): targets.append(s.expr())
            if not s.eat('='): raise Err(line, "several targets need a plain '=', as in  a, b = b, a")
            values.append(s.expr())
            while s.eat(','): values.append(s.expr())
            if len(values) == 1 and values[0][0] == 'call': return ('split', line, targets, values[0])   # q, r = f()
            if len(values) != len(targets): raise Err(line, f"the left side has {len(targets)} targets, but the right side has {len(values)}")
            return ('multi', line, targets, values)
        if s.peek() in ('=','+=','-=','*=','/=','%=','&=','|=','^=','<<=','>>='):
            op = s.next(); return ('assign', line, e, op[:-1], s.expr())
        if e[0] == 'var' and e[2] in ('elif', 'elsif'): raise Err(line, "write 'else if' on the same line as the closing '}'")
        if e[0] != 'call' and not (e[0] == 'try' and e[2][0] == 'call'):
            hint = s.habit(e[2]) if e[0] == 'var' else ''
            s.skip()
            if not hint and s.peek() == '}': hint = ": to return it, write 'return' before it"
            raise Err(line, "this expression does nothing" + hint)
        return ('expr', line, e)

    def match_(s, line, as_value=False):
        """match value { pattern { ... } }. As a value, each { } holds one expression, like an 'if' used as a value."""
        def arm():
            if not as_value: return s.block()
            s.need('{'); s.skip(); l = s.line(); v = s.expr(); s.skip()
            if not s.eat('}'): raise Err(s.line(), "a 'match' used as a value takes one expression in each { }")
            return [('give', l, v)]
        value = s.expr(); s.need('{'); s.skip(); arms = []
        while not s.eat('}'):
            l = s.line()
            if s.eat('else'): arms.append((l, None, [], arm())); s.skip(); continue   # every variant not listed
            def pattern():
                if s.kind() in ('int', 'str', 'float', 'fstr') or s.peek() in ('-', 'true', 'false'):   # an int or str value
                    e = s.expr()
                    if e[0] == 'bin' and e[2] == '|' and int_literal(e[3]) and int_literal(e[4]):
                        raise Err(e[1], "'|' here is bit-or, not 'either': list the values with commas, as in  1, 2 { ... }")
                    return e
                l, v = s.line(), s.variant_name()
                if v == '_': raise Err(l, "there is no '_' arm: write  else { ... }")
                if s.peek() == '.':
                    if v not in s.imports: raise Err(l, f'add import "{v}" at the top to match its variants')
                    s.next(); v += '.' + s.name()
                if s.peek() in ('|', 'or'): raise Err(l, "one arm names several values with commas, as in  Red, Blue { ... }")
                return ('var', l, v)
            found, binds = [pattern()], []
            while s.eat(','): found.append(pattern())
            v = found[0][2] if len(found) == 1 and found[0][0] == 'var' else ('values', found)
            if s.eat('('):
                while not s.eat(')'):
                    binds.append(s.name())
                    if s.peek() != ')': s.need(',')
            if binds and s.peek() == ',': raise Err(l, "an arm with several variants lists only their names, without ( ): give a variant whose values you need its own arm")
            if s.peek() == '=' and s.t[s.i+1][1] == '>': raise Err(s.line(), "there is no '=>': write the block right after the pattern, as in  Red { ... }")
            arms.append((l, v, binds, arm())); s.skip()
        return ('pick' if as_value else 'match', line, value, arms)

    def if_(s, line):
        c = s.expr(); a = s.block(); b = []
        save = s.i; s.skip()
        if s.eat('else'):
            l = s.line()
            b = [s.if_(l)] if s.eat('if') else s.block()
        else: s.i = save
        return ('if', line, c, a, b)

    def choice(s, line):
        """if c { a } else { b } used as a value: each branch is one expression."""
        c = s.expr()
        def branch():
            s.need('{'); s.skip(); v = s.expr(); s.skip()
            if not s.eat('}'): raise Err(s.line(), "an 'if' used as a value takes one expression in each { }")
            return v
        a = branch(); s.skip()
        if not s.eat('else'): raise Err(line, "an 'if' used as a value needs an 'else'")
        l = s.line()
        return ('choice', line, c, a, s.choice(l) if s.eat('if') else branch())

    def fstring(s, raw, line):
        """f"a{x}b" is "a" + str(x) + "b"; {{ and }} are plain braces."""
        parts, text, i, body = [], '', 0, raw[2:-1]
        while i < len(body):
            c = body[i]
            if c == '\\' or body[i:i+2] in ('{{', '}}'):
                text += body[i:i+2] if c == '\\' else c; i += 2
            elif c == '{':
                depth, j = 1, i + 1
                while j < len(body) and depth:
                    quoted = STRING.match(body, j)   # braces inside a str do not count
                    if quoted: j = quoted.end(); continue
                    depth += {'{': 1, '}': -1}.get(body[j], 0); j += 1
                inner = body[i+1:j-1]
                if depth or '\\' in STRING.sub('', inner): raise Err(line, "in f\"...\" close each { with }, and use \\ only inside a quoted str")
                if not inner.strip(): raise Err(line, "empty {} in f\"...\": write {{}} for plain braces")
                if text: parts.append(('str', line, f'"{text}"')); text = ''
                places, align, zero, width = None, '', 0, 0
                # {x:.2} is x with 2 decimal places; {x:8}, {x:<8}, {x:>8} and {x:08} pad it to 8 characters
                spec = re.search(r':\s*([<>]?)(0?)([1-9]\d*)?(?:\.(\d+)f?)?\s*$', inner)
                if spec and (spec[3] or spec[4]) and (spec[3] or not (spec[1] or spec[2])):
                    align, zero, width = spec[1], int(bool(spec[2])), int(spec[3] or 0)
                    places, inner = None if spec[4] is None else int(spec[4]), inner[:spec.start()]
                    if places is not None and places > 17: raise Err(line, "at most 17 decimal places")
                    if width > 1000: raise Err(line, "a width in f\"...\" can be at most 1000")
                    if zero and align == '<': raise Err(line, "zeros go in front, so {x:<08} is not possible")
                    if not inner.strip(): raise Err(line, "put a value before the ':' inside {}")
                saved = s.t, s.i
                s.t, s.i = lex(inner, line, line), 0
                value = s.expr()
                if s.kind() not in ('nl', 'eof'):
                    hint = ": the formats are {x:8}, {x:<8}, {x:>8}, {x:08} and {x:.2}" if s.peek() == ':' else ''
                    raise Err(line, f"unexpected {s.peek()!r} inside {{}} in f\"...\"" + hint)
                s.t, s.i = saved
                if width: parts.append(('pad', line, value, places, width, align, zero))
                else: parts.append(('call', line, 'str', [value]) if places is None else ('fixed', line, value, places))
                i = j
            elif c == '}': raise Err(line, "write }} for a plain } in f\"...\"")
            else: text += c; i += 1
        if text or not parts: parts.append(('str', line, f'"{text}"'))
        e = parts[0]
        for part in parts[1:]: e = ('bin', line, '+', e, part)
        return e

    def expr(s, minp=1):
        line = s.line()
        if s.eat('not'): left = ('not', line, s.expr(3))
        elif s.eat('-'): left = ('neg', line, s.expr(11))
        elif s.eat('~'): left = ('flip', line, s.expr(11))
        elif s.eat('try'):
            if s.peek() == '{': raise Err(line, "there are no exceptions: put 'try' before a call that returns a Result, or use match")
            left = ('try', line, s.postfix())
        else: left = s.postfix()
        while True:
            absent = s.peek() == 'not' and s.t[s.i+1][1] == 'in'   # x not in xs
            op = 'in' if absent else s.peek()
            if op not in PREC or PREC[op] < minp: break
            line = s.line(); s.i += 2 if absent else 1
            left = ('bin', line, op, left, s.expr(PREC[op] + 1))
            if absent: left = ('not', line, left)
        return left

    def anonymous(s, line):
        """fn(x: int) -> int { ... } written where a function is passed. It becomes an ordinary function of the file.
        The types may be left out, as in  fn(x) { return x > 0 } : closure() then takes them from where it is passed."""
        if s.peek() != '(': raise Err(line, "functions are declared at the top level; one written inside another has no name: fn(x: int) -> int { ... }")
        name = f"lambda${int(line)}_{len(s.lambdas)}"
        s.lambdas[name] = None   # takes the name before the body, which may hold more of these
        s.next(); params = []
        while not s.eat(')'):
            p = s.name(); params.append((p, s.param_type() if s.eat(':') else None))
            if s.peek() != ')': s.need(',')
        ret = s.result_type() if s.eat('->') else None
        s.lambdas[name] = (params, ret, s.block(), line); s.var_params[name] = set()
        LAMBDA_NAMES[name] = set(names_in(s.lambdas[name][2])) - {p for p, _ in params}
        return ('var', line, name)

    def map_literal(s, line):
        """{}, {k: v, ...} or the set {a, b, ...}, after the '{'. A set's pairs have no value."""
        pairs = []; s.skip()
        while not s.eat('}'):
            key = s.expr()
            if s.peek() in (',', '}') and all(v is None for _, v in pairs): pairs.append((key, None)); s.skip()
            else:
                s.need(':'); s.skip()
                pairs.append((key, s.expr())); s.skip()
            if not s.eat(','): s.need('}'); break
            s.skip()
        return ('map', line, pairs)

    def postfix(s):
        line, k, v = s.line(), s.kind(), s.peek()
        if k == 'int': s.next(); e = ('int', line, int_value(v))
        elif k == 'float': s.next(); e = ('float', line, v.replace('_', ''))
        elif k == 'str': s.next(); e = ('str', line, v)
        elif k == 'fstr': s.next(); e = s.fstring(v, line)
        elif v in ('true', 'false'): s.next(); e = ('bool', line, v)
        elif s.eat('('): e = s.expr(); s.need(')')
        elif s.eat('if'): e = s.choice(line)
        elif s.eat('match'): e = s.match_(line, True)
        elif s.eat('{'): e = s.map_literal(line)
        elif s.eat('fn'): e = s.anonymous(line)
        elif s.eat('['):
            if s.eat(']'): e = ('array', line, [])
            else:
                first = s.expr()
                if s.eat('\n') or s.eat(';'):
                    at = s.i; n = s.size()
                    if n is None or s.peek() != ']':   # an expression: a constant one is worked out here, others are for lists only
                        s.i = at; n = s.expr()
                        try:
                            t, v = s.fold(n)
                            if t == 'int': n = v
                        except Err: pass
                        if isinstance(n, int) and n < 0: raise Err(line, "a repeat count cannot be negative")
                    e = ('repeat', line, first, n)
                else:
                    items = [first]
                    while s.eat(','):
                        if s.peek() == ']': break
                        items.append(s.expr())
                    e = ('array', line, items)
                s.need(']')
        else:
            n = s.variant_name()
            if n in s.imports and s.peek() == '.' and [t[0] for t in s.t[s.i+1:s.i+2]] == ['name'] and s.t[s.i+2][1] == '(':
                s.next(); n += '.' + s.next()   # a function of an imported file
            elif s.peek() == '.' and (f"{n}.{s.t[s.i+1][1]}" in s.consts or f"{n}.{s.t[s.i+1][1]}" in s.shared):
                s.next(); n += '.' + s.next()   # a constant or enum variant of an imported file
            if s.eat('('):
                args, names = [], {}
                while not s.eat(')'):
                    if s.kind() == 'name' and s.t[s.i+1][1] == ':' and s.t[s.i+2][1] != ':':   # P(x: 1, y: 2): checked against the fields later
                        at = s.line(); names[len(args)] = (s.next(), at); s.next()
                    args.append(s.expr())
                    if s.peek() == ':': raise Err(s.line(), f"there are no named values: give them in order, as in {n}(a, b)")
                    if s.peek() == '=': raise Err(s.line(), "there are no named values such as sep= or end=: use write() to print without spaces or a new line" if n in ('print', 'write') else f"there are no named values: give them in order, as in {n}(a, b)")
                    if s.peek() != ')': s.need(',')
                if names: args = Args(args); args.names = names
                e = ('call', line, n, args)
            else: e = ('var', line, n)
        while True:
            if s.eat('['):
                l = s.line()
                i = ('int', l, 0) if s.peek() == '..' else s.expr()   # a[..j] starts at the beginning
                if s.eat('..'): e = ('slice', l, e, i, None if s.peek() == ']' else s.expr())   # a[i..] runs to the end
                else: e = ('index', l, e, i)
                s.need(']')
            elif s.eat('.'):
                l, n = s.line(), s.name()
                if not s.eat('('): e = ('field', l, e, n); continue
                # x.f(a) is f(x, a): the same call, so it costs nothing extra
                if e[0] == 'var': DOTTED.add((l, e[2]))
                args = [e]
                while not s.eat(')'):
                    args.append(s.expr())
                    if s.peek() != ')': s.need(',')
                e = ('call', l, Method(n), args)
            else: return e

class Fields(list):
    """The (name, type) fields of a struct. defaults maps a field name to the value used when none is given."""
    defaults = {}

class Args(list):
    """The values of a call where some are written as  name: value. names maps a position to (name, line)."""
    names = {}

DOTTED = set()   # (line, x) for each x.f(...), to suggest a missing import

# ---------- type checker + C generator ----------
PRIM = {'int':'int64_t', 'float':'double', 'bool':'bool', 'str':'ox_str'}
BUILTINS = {'push','pop','print','len','str','int','float','sqrt','write','key','sleep','random','clear','home','window','running','rect','triangle','text','show','input','eof','read_file','args','is_int','is_float','split'}
# the only built-in names a program cannot define itself; its own definition of any other one is used instead
RESERVED = {'push', 'pop', 'print', 'len', 'str', 'int', 'float'}
UI = {'window': ['str','int','int'], 'running': [], 'rect': ['int']*5, 'triangle': ['int']*7, 'text': ['int','int',None,'int'], 'show': [],
      'mouse_x': [], 'mouse_y': [], 'key_text': []}
# enums that come with a built-in call
STD = {'try_read_file': ('FileRead', [('FileText', ['str']), ('FileError', ['str'])]),
       'try_write_file': ('FileWrite', [('Written', []), ('WriteError', ['str'])])}
# generic enums every program has, unless it uses one of their names for something else
PRELUDE = {'Option': (['T'], [('Some', ['T']), ('None', [])]), 'Result': (['T', 'E'], [('Ok', ['T']), ('Err', ['E'])])}
# built-ins of one value that can be passed as functions
AS_VALUE = {'int', 'float', 'str', 'len', 'upper', 'lower', 'trim', 'abs', 'is_int', 'is_float', 'floor', 'ceil', 'round', 'sqrt'}
SET_INDEX = "a set cannot be indexed: test with  x in s, and change it with add() and del()"
# float functions from the C library, and how many values each takes
MATH = {**dict.fromkeys(['sin', 'cos', 'tan', 'asin', 'acos', 'atan', 'exp', 'log', 'log2', 'log10'], 1), 'atan2': 2}
MAX_BYTES = 1_000_000
# type names from other languages
TYPE_HINTS = {**dict.fromkeys(['string', 'String', 'char'], 'str'), **dict.fromkeys(['i8', 'i16', 'i32', 'i64', 'u8', 'u32', 'u64', 'usize', 'long', 'Int'], 'int'),
              **dict.fromkeys(['f32', 'f64', 'double'], 'float'), 'boolean': 'bool',
              **dict.fromkeys(['List[int]', 'Vec[int]', 'list[int]'], '[int]'), **dict.fromkeys(['List[str]', 'Vec[str]', 'list[str]'], '[str]')}

def type_hint(t):
    """What to write for a type named as in another language, or None."""
    m = re.fullmatch(r'(?:dict|Dict|map|Map|HashMap|BTreeMap)\[(.+?), (.+)\]', str(t))
    if m: return f"{{{TYPE_HINTS.get(m[1], m[1])}: {TYPE_HINTS.get(m[2], m[2])}}}"
    m = re.fullmatch(r'(?:set|Set|HashSet|BTreeSet)\[(.+)\]', str(t))
    if m: return f"{{{TYPE_HINTS.get(m[1], m[1])}}}"
    return TYPE_HINTS.get(t)

def tname(t):
    if t is None: return 'nothing'
    if not isinstance(t, tuple): return t
    return f"[{tname(t[1])}]" if t[0] == 'list' else f"[{tname(t[1])}; {t[2]}]"

def is_list(t): return isinstance(t, tuple) and t[0] == 'list'

# anonymous function -> the variable names its body mentions, so that nothing it reads is moved away under it
LAMBDA_NAMES = {}

def is_use(e, name):
    """True if the variable node e reads 'name': directly, or as an anonymous function that mentions it."""
    return e[2] == name or 'lambda$' in e[2] and name in LAMBDA_NAMES.get(e[2].split('.')[-1], ())

def names_in(node):
    if isinstance(node, tuple) and len(node) > 2 and node[0] == 'var':
        yield node[2]
        yield from LAMBDA_NAMES.get(node[2], ())
    if isinstance(node, (tuple, list)):
        for x in node: yield from names_in(x)

def uses(e, name):
    """How many times the variable 'name' appears anywhere inside e."""
    if isinstance(e, tuple) and len(e) > 2 and e[0] == 'var': return int(is_use(e, name))
    return sum(uses(x, name) for x in e) if isinstance(e, (tuple, list)) else 0

def mentions(e, name):
    if isinstance(e, tuple):
        if len(e) > 2 and e[0] == 'var': return is_use(e, name)
        return any(mentions(x, name) for x in e)
    return isinstance(e, list) and any(mentions(x, name) for x in e)

# function and method names from other languages
CALL_HINTS = {**dict.fromkeys(['append', 'push_back'], 'push'), **dict.fromkeys(['length', 'size'], 'len'), **dict.fromkeys(['to_string', 'toString'], 'str'),
              **dict.fromkeys(['to_upper', 'toUpperCase'], 'upper'), **dict.fromkeys(['to_lower', 'toLowerCase'], 'lower'), 'strip': 'trim',
              **dict.fromkeys(['index', 'index_of', 'indexOf'], 'find'), 'splitlines': 'lines',
              'startsWith': 'starts_with', 'endsWith': 'ends_with', 'println': 'print',
              **dict.fromkeys(['to_int', 'parseInt', 'parse_int', 'atoi'], 'int'), **dict.fromkeys(['to_float', 'parseFloat', 'parse_float', 'atof'], 'float')}

# habits from other languages that need more than another name
CALL_ADVICE = {**dict.fromkeys(['includes', 'has_key', 'contains_key'], 'use contains() or has()'),
               'enumerate': 'write  for i, x in xs', 'parse': 'write int(s) or float(s), after checking with is_int(s) or is_float(s)', **dict.fromkeys(['substring', 'substr'], 'take a slice, such as  s[0..3]'),
               **dict.fromkeys(['iter', 'into_iter'], 'not needed: write  for x in xs'), 'dict': 'write  var m: {str: int} = {}', **dict.fromkeys(['isEmpty', 'is_empty', 'empty'], 'write len(x) == 0'), 'items': 'write  for key, value in m',
               **dict.fromkeys(['format', 'printf', 'sprintf'], 'put values in an f-string, such as  f"{x} of {n}"')}

def did_you_mean(name, known):
    close = difflib.get_close_matches(name, list(known), 1)
    return f" (did you mean '{close[0]}'?)" if close else ""

def plain(e):
    """A name or a literal: working it out calls nothing and changes nothing."""
    return e[0] in ('var', 'int', 'float', 'str')
def int_literal(e):
    return e[0] == 'int' or (e[0] == 'neg' and e[2][0] == 'int')

def as_float(e):
    """A whole number written where a float is expected is a float. Only literals: variables need float(x)."""
    if e[0] == 'int': return ('float', e[1], f"{e[2]}.0")
    if e[0] == 'neg' and e[2][0] == 'int': return ('neg', e[1], as_float(e[2]))
    return e

class Changing(str):
    """The name in  for var x in xs, whose items the loop may change."""

def root_name(e):
    while e[0] in ('field', 'index'): e = e[2]
    return e[2] if e[0] == 'var' else None

def runtime_sized(e):
    """[x; n] with n known only at run time, here or inside, as in [[0; n]; 2]."""
    if e[0] == 'repeat': return not isinstance(e[3], int) or runtime_sized(e[2])
    return e[0] == 'array' and any(runtime_sized(x) for x in e[2])

def jagged(e):
    """Rows of different lengths, as in [[1, 2], [3]], which only lists can hold."""
    if e[0] != 'array' or not all(x[0] == 'array' for x in e[2]): return False
    return len({len(x[2]) for x in e[2]}) > 1 or any(jagged(x) for x in e[2])

MORE_BUILTINS = {'is_null', 'abs', 'min', 'max', 'find', 'join', 'floor', 'ceil', 'round', 'pow', 'trim', 'write_file', 'exit', 'eprint', 'starts_with', 'ends_with', 'lower', 'upper', 'chr', 'try_read_file', 'try_write_file', 'assert', 'panic', 'copy', 'insert', 'remove', 'time_ms', 'unwrap_or', 'unix_time', 'format_time', 'contains', 'replace', 'reverse', 'sort_by', 'sum', 'add', 'keys', 'values', 'extend', 'env', 'list_dir', 'is_file', 'is_dir', 'append_file', 'make_dir', 'remove_file', 'rename_file', 'run', 'read_part', *MATH}

def substitute(t, bound):
    """The type t with each type parameter replaced."""
    if t is None: return None
    if isinstance(t, Several): return Several([substitute(x, bound) for x in t.items])
    if is_set(t): return Set(substitute(t.key, bound))
    if is_map(t): return Map(substitute(t.key, bound), substitute(t.val, bound))
    if isinstance(t, Func): return type(t)([substitute(x, bound) for x in t.args], substitute(t.ret, bound))
    if isinstance(t, App): return App(t.base, [substitute(x, bound) for x in t.args])
    if isinstance(t, tuple): return (t[0], substitute(t[1], bound), *t[2:])
    return bound.get(t, t)

def substitute_body(node, bound):
    """The same for the types written on 'let' and 'var' in a function body."""
    if isinstance(node, list):
        out = [substitute_body(x, bound) for x in node]
        if isinstance(node, Args): out = Args(out); out.names = node.names
        return out
    if not isinstance(node, tuple): return node
    if len(node) == 6 and node[0] == 'let': return (*node[:4], substitute(node[4], bound), substitute_body(node[5], bound))
    return tuple(substitute_body(x, bound) for x in node)

def type_names(t):
    """Every plain type name written inside t."""
    if t is None: return set()
    if is_map(t): return type_names(t.key) | type_names(t.val)
    if isinstance(t, Func): return set().union(type_names(t.ret), *map(type_names, t.args))
    if isinstance(t, App): return {t.base}.union(*map(type_names, t.args))
    if isinstance(t, Several): return set().union(*map(type_names, t.items))
    if isinstance(t, tuple): return type_names(t[1])
    return {t}

def unify(t, got, names, bound):
    """Learns type parameters by matching a parameter's type against the type passed. Mismatches are reported by the caller."""
    if isinstance(t, App):
        if isinstance(got, App) and got.base == t.base:
            for a, b in zip(t.args, got.args): unify(a, b, names, bound)
    elif is_map(t):
        if is_map(got): unify(t.key, got.key, names, bound); unify(t.val, got.val, names, bound)
    elif isinstance(t, Func):
        if isinstance(got, Func) and len(got.args) == len(t.args):
            for a, b in zip(t.args, got.args): unify(a, b, names, bound)
            if t.ret is not None and got.ret is not None: unify(t.ret, got.ret, names, bound)
    elif isinstance(t, tuple):
        if isinstance(got, tuple) and (got[0] == t[0] or t[0] == 'list' and got[0] == 'arr'): unify(t[1], got[1], names, bound)
    elif t in names and got is not None: bound.setdefault(t, Func(got.args, got.ret) if isinstance(got, Stored) else got)   # never a parameter's type

class Gen:
    def __init__(s, structs, fns, var_params, enums, consts, views, generics, templates, handles, enum_templates):
        s.files_counted, s.file_names = -1, set()
        s.templates, s.handles, s.enum_templates = templates, handles, enum_templates
        s.generics, s.made, s.queue = generics, {}, []   # made: (function, types) -> the name of that copy
        s.consts, s.views = consts, views
        s.enums, s.variants, s.prefix = Enums(enums, enum_templates), {}, ''   # variant name -> (enum, tag, payload types)
        s.var_params = var_params
        s.structs, s.fns, s.types, s.done, s.sizes = Structs(structs, templates), fns, [], {}, {}
        s.pending, s.helpers, s.lists, s.cnames = {}, {}, 0, {}
        s.includes, s.libs = {}, {}   # for extern functions, in the order first seen   # list functions waiting for their item type; print and == functions
        s.ui = s.fs = s.proc = False
        s.serial = serial_functions(fns, {f for fields, _ in structs.values() for f, t in fields if isinstance(t, Func)}, {*structs, *templates, *(v for vs, _ in enums.values() for v, _ in vs), *(v for _, vs, _ in enum_templates.values() for v, _ in vs)})
        s.n, s.out, s.scopes, s.loops, s.ret, s.par = 0, [], [], 0, None, None
        s.names = {}   # syntax node id -> (node, names used in it), see names_in
        s.trace, s.traced = False, False   # --trace; traced: this function keeps a record of its calls
        s.debug, s.at = None, 0   # debug: the source files, for --debug; at: the line being compiled
        s.outer, s.caps = None, {}   # while an anonymous function is compiled: the frame around it, and what it used from there
        s.protos, s.bodies, s.closures, s.thunks, s.frame = [], [], {}, {}, 0
        s.unpacking = None   # the one expression that may give several values
        s.items = {}   # 'for' item -> the list it comes from, for error messages
        s.borrows = {}   # a 'let' naming part of a value -> the variable it is part of, which cannot change while the name is used
        s.parts = {}   # the same for every such name still in scope, for error messages
        s.giving = None   # [C variable, type] of the 'match' value being built
        s.reading = {}   # variables a 'for' or 'match' is borrowing from (name -> which): they cannot change

    def ctype(s, t, line):
        if t is None: return 'void'
        if isinstance(t, str) and t in PRIM: s.sizes[t] = 24 if t == 'str' else 8; return PRIM[t]
        if t in s.done:
            if s.done[t] is None: raise Err(line, f"type {tname(t)} contains itself: hold it in a list instead, as in [{tname(t)}]")
            return s.done[t]
        s.done[t] = None
        if isinstance(t, Func):
            for a in (*t.args, t.ret):
                if isinstance(a, str) and a in s.done and s.done[a] is None: raise Err(line, f"a function field cannot take or return its own struct, {tname(a)}, yet")
            args = ', '.join(f"const {s.ctype(a, line)} *" if s.byref(a, line) else s.ctype(a, line) for a in t.args) or 'void'
            ret = s.ctype(t.ret, line); name = f"F{len(s.done)}"
            s.types.append(f"typedef struct {{ {ret} (*f)({', '.join(['const void *'] + ([args] if t.args else []))}); const void *e; }} {name};")
            s.done[t], s.sizes[t] = name, 16
            return name
        if t in s.handles:   # a pointer (or other handle) of a C library
            header, spelled, _ = s.handles[t]
            s.includes[header] = True
            name = 'h_' + t.replace('.', '$')
            s.types.append(f"typedef {spelled} {name};")
            s.done[t], s.sizes[t] = name, 8
            return name
        held = (t.key, t.val) if is_map(t) else (t[1],) if isinstance(t, tuple) else ()
        if any(isinstance(h, Func) for h in held): raise Err(line, "functions cannot be stored in a list, array or map yet")
        if is_map(t): return s.map_type(t, line)
        if isinstance(t, tuple) and t[0] != 'list' and is_map(t[1]): raise Err(line, "a map cannot be stored in an array yet: use a list")
        if is_list(t):
            item = t[1]
            # A list of a struct or enum that is not finished yet only needs a pointer to it, so a type can
            # hold a list of itself. The list's functions are added once the item type is complete.
            later = isinstance(item, str) and (item in s.structs or item in s.enums) and not s.done.get(item)
            e = (s.cname(item) if item in s.structs else s.ename(item)) if later else s.ctype(item, line)
            s.lists += 1; name = f"L{s.lists}"
            s.types.append(f"typedef struct {{ {'struct ' if later else ''}{e} *data; int64_t len, cap; }} {name};")
            s.done[t], s.sizes[t] = name, 24
            if later:
                s.types.append(f"static void ox_free_{name}({name} *l);")
                s.pending.setdefault(item, []).append((name, e, item))
            else: s.list_functions(name, e, item)
            return name
        if isinstance(t, tuple):
            if is_list(t[1]): raise Err(line, "an array cannot hold lists yet")
            e = s.ctype(t[1], line)
            if s.owns(t[1]): raise Err(line, "an array cannot hold a value with a list")
            if t[2] < 1: raise Err(line, "array size must be at least 1")
            name, size = f"A{len(s.types)}_{t[2]}", s.sizes[t[1]] * t[2]
            body = f"{e} v[{t[2]}];"
        elif t in s.structs:
            fields, l = s.structs[t]; name = s.cname(t); body, size = '', 0
            if isinstance(t, Several): name = f"R{len(s.done)}"   # (int, [int]) and ([int], int) must not share a name
            for f, ft in fields:
                if isinstance(t, App) and isinstance(ft, Func): raise Err(line, "a generic struct cannot hold a function yet")
                if is_map(ft) and (ft.val == t or t in s.inside(ft.val)): raise Err(l, "a struct cannot hold itself through a map yet: use a list")
                body += f"{s.ctype(ft, l)} f_{f}; "; size += s.sizes[ft]
        elif t in s.enums:
            variants, l = s.enums[t]; name = s.ename(t)
            if isinstance(t, App):
                for v, types in variants:
                    if any(x not in PRIM and x not in s.structs and x not in s.enums and not is_list(x) for x in types):
                        raise Err(line, f"{tname(t)}: '{v}' can only hold int, float, bool, str, a struct, an enum or a list")
            union, size = '', 0
            for v, types in variants:
                fields, total = '', 0
                for i, pt in enumerate(types):
                    fields += f"{s.ctype(pt, l)} a{i}; "; total += s.sizes[pt]
                if types: union += f"struct {{ {fields}}} v_{v.replace('.', '$')}; "
                size = max(size, total)
            body = "int64_t tag; " + (f"union {{ {union}}} u;" if union else "")
            size += 8
        else:
            use = type_hint(t)
            base = t.base if isinstance(t, App) else t
            generic = s.templates.get(base) or s.enum_templates.get(base)
            if generic:
                n = len(generic[0])
                raise Err(line, f"'{base}' takes {n} type{'s' * (n > 1)}, as in {base}[{', '.join(['int'] * n)}]")
            if not use: use = next((k for k in [*s.structs, *s.enums] if str(k).endswith(f'.{t}')), None)
            raise Err(line, f"unknown type '{t}'" + (f": use '{use}'" if use else ''))
        if size > MAX_BYTES: raise Err(line, f"{tname(t)} is too big for the stack (limit 1 MB): use a list, as in  var xs: [int] = [0; n]")
        s.types.append(f"typedef struct {name if isinstance(t, str) else ''} {{ {body} }} {name};")
        if s.drops(t) and t in s.enums:
            for fn, arg in (('free', ''), ('retain', 'const ')):
                if fn == 'retain' and s.owns(t): continue
                body = ''
                for tag, (v, types) in enumerate(s.enums[t][0]):
                    calls = ''.join(f"ox_{fn}_{s.ctype(pt, line)}(({s.ctype(pt, line)} *)&p->u.v_{v.replace('.', '$')}.a{i}); " for i, pt in enumerate(types) if s.drops(pt))
                    if calls: body += f"if (p->tag == {tag}) {{ {calls}}} "
                s.types.append(f"static inline void ox_{fn}_{name}({arg}{name} *p) {{ {body}}}")
        elif s.drops(t):
            if isinstance(t, tuple): parts = [(f"p->v[i]", t[1])]
            else: parts = [(f"p->f_{f}", ft) for f, ft in s.structs[t][0] if s.drops(ft)]
            loop = f"for (int64_t i = 0; i < {t[2]}; i++) " if isinstance(t, tuple) else ""
            for fn, arg in (('free', ''), ('retain', 'const ')):
                if fn == 'retain' and s.owns(t): continue
                body = ''.join(f"{loop}ox_{fn}_{s.ctype(pt, line)}(({s.ctype(pt, line)} *)&{c}); " for c, pt in parts)
                s.types.append(f"static inline void ox_{fn}_{name}({arg}{name} *p) {{ {body}}}")
        s.done[t], s.sizes[t] = name, size
        for waiting in s.pending.pop(t, []): s.list_functions(*waiting)
        return name

    def ename(s, t): return s.cname(t) if isinstance(t, App) else 'e_' + t.replace('.', '$')

    def generic_variant(s, name):
        return name in s.variants and s.variants[name][0] in s.enum_templates

    def variant(s, name, t):
        """(enum, tag, payload types) of a variant, where t is the enum if it is generic."""
        enum, tag, types = s.variants[name]
        if enum in s.enum_templates: enum, types = t, s.enums[t][0][tag][1]
        return enum, tag, types

    def cname(s, t):
        if isinstance(t, App): return s.cnames.setdefault(t, f"s_G{len(s.cnames)}$")
        return 's_' + re.sub(r'[^\w$]+', '$', t)

    def list_functions(s, name, e, item):
        s.types.append(f'''static inline void ox_push_{name}({name} *l, {e} v) {{ if (l->len == l->cap) {{ int64_t c = l->cap ? l->cap * 2 : 8; void *p = (uint64_t)c > SIZE_MAX / sizeof v ? 0 : realloc(l->data, (size_t)c * sizeof v); if (!p) ox_die("out of memory", 0); l->data = p; l->cap = c; }} l->data[l->len++] = v; }}
static inline {e} ox_pop_{name}({name} *l, int line) {{ if (!l->len) ox_die("pop() from an empty list", line); return l->data[--l->len]; }}
static inline void ox_insert_{name}({name} *l, int64_t i, {e} v, int line) {{ if (i < 0 || i > l->len) ox_die("insert() position out of range", line); ox_push_{name}(l, v); memmove(l->data + i + 1, l->data + i, (size_t)(l->len - 1 - i) * sizeof v); l->data[i] = v; }}
static inline {e} ox_remove_{name}({name} *l, int64_t i, int line) {{ if (i < 0 || i >= l->len) ox_die("remove() position out of range", line); {e} v = l->data[i]; memmove(l->data + i, l->data + i + 1, (size_t)(--l->len - i) * sizeof v); return v; }}
static inline void ox_free_{name}({name} *l) {{ {f"for (int64_t i = 0; i < l->len; i++) ox_free_{e}(&l->data[i]); " if s.drops(item) else ""}free(l->data); }}''')

    def map_type(s, t, line):
        """Entries are kept in insertion order; 'slots' is a hash table of entry number + 1."""
        if t.key not in ('int', 'str'): raise Err(line, f"{'a set holds' if is_set(t) else 'map keys must be'} int or str, not {tname(t.key)}")
        k, v = s.ctype(t.key, line), s.ctype(t.val, line)
        if is_map(t.val): raise Err(line, "a map cannot hold maps yet")
        n = f"M{len(s.types)}"
        keep_k = f"ox_retain_{k}(&key); " if t.key == 'str' else ""
        keep_v = f"ox_retain_{v}(&val); " if s.counted(t.val) else ""
        drop_v = f"ox_free_{v}(&m->vals[at]); " if s.drops(t.val) else ""
        drops = (f"ox_free_{k}(&m->keys[i]); " if t.key == 'str' else "") + (f"ox_free_{v}(&m->vals[i]); " if s.drops(t.val) else "")
        loop = f"for (int64_t i = 0; i < m->used; i++) if (!m->dead[i]) {{ {drops}}} " if drops else ""
        drop_gone = (f"ox_free_{k}(&m->keys[at]); " if t.key == 'str' else "") + drop_v
        # While an int map's keys are first, first + 1, first + 2 ... (ids, counters), a key's place is known without hashing.
        # gaps says that this has stopped being true: a key out of order was added, or one was removed.
        ordered = f"\n    if (!m->gaps) {{ uint64_t at = m->len ? (uint64_t)key - (uint64_t)m->keys[0] : 0; return m->len && at < (uint64_t)m->used ? (int64_t)at : -1; }}\n   " if t.key == 'int' else ''
        note_gap = "if (m->used && (uint64_t)key - (uint64_t)m->keys[0] != (uint64_t)m->used) m->gaps = 1;\n    " if t.key == 'int' else ''
        s.types.append(f'''typedef struct {{ {k} *keys; {v} *vals; uint8_t *dead; int64_t *slots; int64_t len, used, cap, gaps; }} {n};   /* len live entries of used; 2 * cap slots */
static inline int64_t *ox_slot_{n}(const {n} *m, {k} key, uint64_t h) {{   /* a slot is the top half of the hash, then entry number + 1 */\n    uint64_t mask = (uint64_t)m->cap * 2 - 1, i = h & mask, s;\n    while ((s = (uint64_t)m->slots[i]) && (s >> 32 != h >> 32 || (m->used != m->len && m->dead[(uint32_t)s - 1]) || !ox_eq_{k}(m->keys[(uint32_t)s - 1], key))) i = (i + 1) & mask;\n    return &m->slots[i];\n}}\nstatic inline int64_t ox_find_{n}(const {n} *m, {k} key) {{{ordered} return m->len ? (int64_t)(uint32_t)*ox_slot_{n}(m, key, ox_hash_{k}(key)) - 1 : -1; }}\nstatic void ox_rebuild_{n}({n} *m, int line) {{   /* drops dead entries, keeping the order, and grows if more than half are live */
    int64_t c = !m->cap ? 8 : m->len > m->cap / 2 ? m->cap * 2 : m->cap, j = 0;
    if ((uint64_t)c > 0x80000000u || (uint64_t)c > SIZE_MAX / 2 / (sizeof *m->keys + sizeof *m->vals + 17)) ox_die("out of memory", line);
    for (int64_t i = 0; i < m->used; i++) if (!m->dead[i]) {{ m->keys[j] = m->keys[i]; m->vals[j] = m->vals[i]; j++; }}
    {k} *ks = realloc(m->keys, (size_t)c * sizeof *ks); if (!ks) ox_die("out of memory", line); m->keys = ks;
    {v} *vs = realloc(m->vals, (size_t)c * sizeof *vs); if (!vs) ox_die("out of memory", line); m->vals = vs;
    free(m->dead); m->dead = calloc((size_t)c, 1); free(m->slots); m->slots = calloc((size_t)c * 2, sizeof *m->slots); if (!m->dead || !m->slots) ox_die("out of memory", line);
    m->cap = c; m->used = j;
    for (int64_t i = 0; i < j; i++) {{ uint64_t h = ox_hash_{k}(m->keys[i]); *ox_slot_{n}(m, m->keys[i], h) = (int64_t)(h >> 32 << 32 | (uint64_t)(i + 1)); }}
}}
static inline int64_t ox_at_{n}(const {n} *m, {k} key, int line) {{ int64_t at = ox_find_{n}(m, key); if (at < 0) ox_no_key_{k}(key, line); return at; }}
static inline void ox_set_{n}({n} *m, {k} key, {v} val, int line) {{
    int64_t at = ox_find_{n}(m, key);
    if (at >= 0) {{ {keep_v}{drop_v}m->vals[at] = val; return; }}
    if (m->used == m->cap) ox_rebuild_{n}(m, line);
    uint64_t h = ox_hash_{k}(key); int64_t *slot = ox_slot_{n}(m, key, h);
    {note_gap}{keep_k}{keep_v}m->keys[m->used] = key; m->vals[m->used] = val; *slot = (int64_t)(h >> 32 << 32 | (uint64_t)++m->used); m->len++;
}}
static inline void ox_del_{n}({n} *m, {k} key) {{
    int64_t at = ox_find_{n}(m, key);
    if (at >= 0) {{ {drop_gone}m->dead[at] = 1; m->len--; m->gaps = 1; }}
}}
static inline void ox_free_{n}({n} *m) {{ {loop}free(m->keys); free(m->vals); free(m->dead); free(m->slots); }}''')
        s.done[t], s.sizes[t] = n, 64
        return n

    def owns(s, t):
        """True for types that own memory: lists, and structs holding one. They move and are never copied."""
        if isinstance(t, str) and t in s.enums: return any(s.owns(pt) for _, types in s.enums[t][0] for pt in types)
        return is_list(t) or is_map(t) or (isinstance(t, str) and t in s.structs and any(s.owns(ft) for _, ft in s.structs[t][0]))
    def inside(s, t):
        """Every type held by a value of type t, directly or further down."""
        seen, todo = set(), [t]
        while todo:
            x = todo.pop()
            if isinstance(x, tuple): held = [x[1]]
            elif x in s.structs: held = [ft for _, ft in s.structs[x][0]]
            elif x in s.enums: held = [pt for _, types in s.enums[x][0] for pt in types]
            else: held = []   # a plain type or a map
            for h in held:
                if h not in seen: seen.add(h); todo.append(h)
        return seen
    def has_str(s, t): return t == 'str' or 'str' in s.inside(t)
    def helper(s, kind, t, line, params, body):
        """The C function that prints or compares a type which holds itself, written the first time it is needed."""
        if (kind, t) not in s.helpers:
            name = s.helpers[kind, t] = f"ox_{kind}_{s.ctype(t, line)}"
            returns = 'bool' if kind == 'same' else 'void'
            s.types.append(f"static {returns} {name}({params});")
            saved, s.out = s.out, []
            s.emit(f"static {returns} {name}({params}) {{"); body(); s.emit("}")
            s.types.append('\n'.join(s.out)); s.out = saved
        return s.helpers[kind, t]
    def counted(s, t):
        """Copyable values holding strings: each copy retains them and releases them when it goes away."""
        return t is not None and s.has_str(t) and not s.owns(t)
    def drops(s, t): return s.owns(t) or s.has_str(t)
    def retain(s, t, c, line): s.emit(f"ox_retain_{s.ctype(t, line)}(&{c});")
    def no_copy(s, t, line):
        raise Err(line, "lists cannot be copied by assignment; copy(xs) makes a second one" if is_list(t) else "sets cannot be copied by assignment; copy(s) makes a second one" if is_set(t) else "maps cannot be copied by assignment; copy(m) makes a second one" if is_map(t) else f"{t} holds a list and cannot be copied by assignment; copy() makes a second one")

    def emit(s, x): s.out.append(x)
    def temp(s, t, val, line, owned=False):
        s.n += 1; n = f"t{s.n}"
        if s.counted(t): s.hold(t, n, val, line, owned)
        else: s.emit(f"__attribute__((unused)) {s.ctype(t, line)} {n} = {val};")
        return n
    def hold(s, t, name, val, line, owned=False):
        """A variable holding strings keeps one reference to each and releases them at the end of its scope.
        owned: val already carries the references (a new string, a function result or a popped value)."""
        s.own(t, name, val, line)
        if not owned: s.retain(t, name, line)
    def local(s, n, line=0):
        return s.find(n, (s.scopes, s.caps, s.outer), line)
    def find(s, n, frame, line):
        """The entry of variable n, or None. A variable from around an anonymous function becomes one of its captures,
        read-only inside: a plain value is copied when the function is passed, a list or map is borrowed."""
        scopes, caps, outer = frame
        for sc in reversed(scopes):
            if n in sc: return sc[n]
        e = outer and s.find(n, outer, line)
        if not e: return None
        t = e[0]
        borrowed = not isinstance(t, Func) and s.owns(t)
        caps[n] = (t, e[2], borrowed)
        scopes[0][n] = (t, False, f'(*o_env->c_{n})' if borrowed else f'o_env->c_{n}')
        return scopes[0][n]
    def lookup(s, n, line):
        found = s.local(n, line)
        if found: return found
        if n in s.consts: return s.constant(n)
        if n in s.views: raise Err(line, f"'{n}' is an imported file and has no such constant (to call a function, add '()')")
        if n in ('null', 'nil', 'None'): raise Err(line, f"there is no '{n}': every variable holds a value")
        if n in ('True', 'False'): raise Err(line, f"write '{n.lower()}', not '{n}'")
        if (line, n) in DOTTED: raise Err(line, f"unknown variable '{n}' (if it is a file, add import \"{n}\" at the top)")
        if 'lambda$' in n: raise Err(line, "an anonymous function can only be passed to a parameter of type fn(...), or be the key of sort_by")
        if n in s.fns: raise Err(line, f"'{n}' is a function: call it with ( ), or pass it to a parameter of type fn(...)")
        raise Err(line, f"unknown variable '{n}'" + did_you_mean(n, [*s.consts, *(v for v in s.variants if '.' not in v), *(v for sc in s.scopes for v in sc)]))
    def folded(s, e):
        """The value of a constant int expression; raises Err if it is not one."""
        p = Parser([]); p.consts = s.consts
        return p.fold(e)[1]
    def constant(s, n):
        t, v, _ = s.consts[n]
        if t == 'str':
            lit = v.replace('?', '\\?')
            return t, False, f"(ox_str){{{lit}, sizeof {lit} - 1, 0}}"
        if t == 'int':   # a negative one must not look like a safe constant divisor
            return t, False, "INT64_MIN" if v == -2**63 else f"INT64_C({v})" if v >= 0 else f"(-INT64_C({-v}))"
        return t, False, repr(v) if t == 'float' else v
    def big(s, t, line):
        s.ctype(t, line); return s.sizes[t] > 64
    def byref(s, t, line): return not isinstance(t, Func) and (s.owns(t) or s.big(t, line))
    def is_file_name(s, n):
        """Whether n is the file part of a 'file.name' constant or variant. Worked out again only when one is added:
        going through them all for every variable made large programs slow to check."""
        count = len(s.consts) + len(s.variants)
        if count != s.files_counted: s.files_counted, s.file_names = count, {c.split('.', 1)[0] for c in (*s.consts, *s.variants) if '.' in c}
        return n in s.file_names
    def declare(s, n, t, mut, line, ref=False):
        if n in s.variants or s.prefix + n in s.variants: raise Err(line, f"'{n}' is already taken by an enum variant")
        if n in s.consts: raise Err(line, f"'{n}' is already a constant (no shadowing)")
        if s.is_file_name(n): raise Err(line, f"'{n}' is the name of an imported file")
        if any(n in sc for sc in s.scopes): raise Err(line, f"'{n}' already exists (no shadowing)")
        if mut and isinstance(t, Stored): t = Func(t.args, t.ret)
        s.parts.pop(n, None)
        s.scopes[-1][n] = (t, mut, f'(*o_{n})' if ref else 'o_' + n)
    def want(s, got, exp, line, what):
        if got != exp:
            hint = {('int', 'float'): ': write float(x)', ('float', 'int'): ': write int(x)'}
            fix = hint.get((got, exp), '') if isinstance(got, str) and isinstance(exp, str) else ''
            raise Err(line, f"{what}: expected {tname(exp)}, got {tname(got)}{fix}")

    def changed_by(s, e, name):
        """True if evaluating e can change the variable 'name' (push, pop or a var parameter)."""
        if isinstance(e, list): return any(s.changed_by(x, name) for x in e)
        if not isinstance(e, tuple): return False
        if e[0] == 'call':
            changes = {0} if e[2] in ('push', 'pop') or (e[2] in ('sort', 'sort_by', 'reverse', 'set', 'del', 'add', 'insert', 'remove', 'extend') and (s.builtin(e[2]) or e[2] in ACTS_ON)) or (e[2] == 'clear' and len(e[3]) == 1 and s.builtin('clear')) else s.var_params.get(e[2], set())
            if any(i in changes and root_name(a) == name for i, a in enumerate(e[3])): return True
        return any(s.changed_by(x, name) for x in e)

    def builtin(s, name):
        """sort, reverse, replace, set, get, has, del and the math and text helpers in call() are built in unless the program defines that name itself."""
        return isinstance(name, Built) or not any(name in names for names in (s.fns, s.structs, s.variants))

    def own_fn(s, name): return name in s.fns and not isinstance(name, Built)

    def meant(s, name, args):
        """Your get(bank, name) and the built-in get(map, key, x) can both be used: a first value that
        your function cannot take, and the built-in can, means the built-in."""
        base = name.rsplit('.', 1)[-1]
        if not args or base not in ACTS_ON or name.startswith('$.') or name not in s.fns or name in s.generics: return name
        written = args[0][0] in ('array', 'repeat')   # [..]: a list, its item type not looked at here
        t = 'str' if args[0][0] in ('str', 'fstr') else ('list', None) if written else s.result_type(args[0])
        kind = 's' if is_set(t) else 'm' if is_map(t) else 'l' if isinstance(t, tuple) else 't' if t == 'str' else ''
        if not kind or kind not in ACTS_ON[base] or (base in ('min', 'max') and len(args) != 1): return name
        params = s.fns[name][0]
        p = params[0][1] if params else None
        if p == t or (written and isinstance(p, tuple)) or (isinstance(p, tuple) and isinstance(t, tuple) and p[1] == t[1]): return name
        return Built(base)

    def takes_first(s, name, kind):
        """Whether the program's own function of this name can be what  x.name()  means for a new map or list x."""
        if name not in s.fns: return False
        params = s.fns[name][0]
        return bool(params) and (is_map(params[0][1]) if kind == 'm' else isinstance(params[0][1], tuple))

    def search(s, c, ct, d, dt, item, line, what, position=False):
        """Whether d (written as item) is in c, a str or a list or array of plain values. position: where it is first, or -1."""
        if ct == 'str':
            s.want(dt, 'str', line, what)
            return s.temp('bool', f"ox_find({c}, {d}) >= 0", line), 'bool'
        if ct[1] == 'float' and int_literal(item): d, dt = s.expr(item, 'float')
        s.want(dt, ct[1], line, what)
        data, count = (f"{c}.data", f"{c}.len") if is_list(ct) else (f"{c}.v", ct[2])
        found = s.temp('int', '-1', line) if position else s.temp('bool', 'false', line); s.n += 1; i = f"t{s.n}"
        hit = f"{found} = {i if position else 'true'}; break;"
        if isinstance(dt, str) and dt in PRIM:
            same = f"ox_str_eq({data}[{i}], {d})" if dt == 'str' else f"{data}[{i}] == {d}"
            s.emit(f"for (int64_t {i} = 0; {i} < {count}; {i}++) if ({same}) {{ {hit} }}")
        else:   # structs, enums and lists: compared as == does
            s.n += 1; eq = f"t{s.n}"
            s.emit(f"for (int64_t {i} = 0; {i} < {count}; {i}++) {{ bool {eq} = true;")
            s.equal(ct[1], f"{data}[{i}]", d, eq, line)
            s.emit(f"if ({eq}) {{ {hit} }} }}")
        return found, 'int' if position else 'bool'

    def check_index(s, e):
        """In a[i][j] or a[i].f[j], j must not change a: element i has already been looked up."""
        base = e[2]
        while base[0] == 'field': base = base[2]
        n = root_name(base)
        if base[0] == 'index' and n is not None and s.changed_by(e[3], n):
            raise Err(e[1], f"'{n}' is changed by this index while one of its elements is in use")

    def not_negative(s, i, line):
        """xs[-1], as written in Python, would only panic when run: say so now. Not for map keys."""
        if i[0] == 'neg' and i[2][0] == 'int' and int(i[2][2]) or i[0] == 'int' and int(i[2]) < 0:
            raise Err(line, "an index cannot be negative: the last item is  xs[len(xs) - 1]")

    def value(s, e, later, hint=None):
        """Like expr, but the result stays as it was even if a later expression changes the variable."""
        c, t = s.expr(e, hint)
        n = root_name(e)
        if t is None or (isinstance(t, str) and t in PRIM) or n is None or not s.changed_by(later, n): return c, t
        if s.owns(t): raise Err(e[1], f"'{n}' is changed by a later value here, and it cannot be copied")
        return s.temp(t, c, e[1]), t

    def own(s, t, name, val, line):
        """Declare a C variable that owns memory and frees it when it goes out of scope."""
        cl = s.ctype(t, line)
        s.emit(f"__attribute__((unused, cleanup(ox_free_{cl}))) {cl} {name} = {val};")

    def take(s, t, c, line):
        """The value of c, leaving c empty so its cleanup frees nothing."""
        cl = s.ctype(t, line)
        r = s.temp(t, c, line)
        s.emit(f"{c} = ({cl}){{0}};")
        return r

    # returns (C expression, type); side effects are emitted in left-to-right order
    def held_str(s, e):
        """True if e is a str variable, or a str field of a variable."""
        root = e
        while root[0] == 'field': root = root[2]
        return root[0] == 'var' and root[2] not in s.variants and bool(s.local(root[2], e[1])) and s.peek_type(e) == 'str'

    def read_str(s, e, later):
        """For len(), s[i] and s[a..b]: a str variable or field is read where it is, without taking a reference,
        unless 'later', which runs before the read, can change the variable that holds it."""
        root = e
        while root[0] == 'field': root = root[2]
        name = root[2]
        if (s.par and name in s.par[1]) or s.changed_by(later, name):
            return s.expr(e, look=True)
        if e[0] == 'var':
            t, _, c = s.lookup(name, e[1])
            return c, t
        a, ta = s.expr(e[2], look=True)
        return f"{a}.f_{e[3]}", s.field(ta, e[3], e[1])

    # look: the caller only reads a part of the result, so an array or struct element need not be copied
    def expr(s, e, hint=None, look=False):
        if hint == 'float': e = as_float(e)
        k, line = e[0], e[1]
        if k == 'int':
            if e[2] > 2**63 - 1: raise Err(line, "integer is too large")
            return f"INT64_C({e[2]})", 'int'
        if k == 'float': return e[2], 'float'
        if k in ('done', 'moved'): return e[2], e[3]
        if k == 'str':
            lit = e[2].replace('?', '\\?')
            if os.environ.get('OXY_HEAP_STRINGS'):   # for tests: make literals counted, so sanitizers check the counting
                return s.temp('str', f"ox_heap({lit}, sizeof {lit} - 1)", line, True), 'str'
            return f"(ox_str){{{lit}, sizeof {lit} - 1, 0}}", 'str'
        if k == 'bool': return e[2], 'bool'
        if k == 'try': return s.try_(e[2], line)
        if k == 'pad':
            _, _, value, places, width, align, zero = e
            c, t = s.expr(value)
            if zero and t not in ('int', 'float'): raise Err(line, f"zero padding needs a number, not {tname(t)}")
            done = ('done', line, c, t)
            text, _ = s.expr(('call', line, 'str', [done]) if places is None else ('fixed', line, done, places))
            left = int(align == '<' or (not align and t not in ('int', 'float') and not zero))   # numbers line up on the right
            return s.temp('str', f"ox_pad({text}, {width}, {left}, {zero})", line, True), 'str'
        if k == 'fixed':
            c, t = s.expr(e[2])
            if t != 'float': raise Err(line, f"decimal places need a float, not {tname(t)}" + (": write float(x)" if t == 'int' else ''))
            return s.temp('str', f"ox_str_fixed({c}, {e[3]})", line, True), 'str'
        if k == 'map' and not e[2]: raise Err(line, "{} only starts a new map with a type, like  var m: {str: int} = {}")
        if k == 'map': raise Err(line, "a map can only be written where one is stored or returned: put it in a variable first, like  var m = {\"a\": 1}")
        if k == 'var':
            if e[2] in s.variants:
                base, _, types = s.variants[e[2]]
                if types: raise Err(line, f"'{e[2]}' takes {nvalues(len(types))}")
                if base in s.enum_templates and not (isinstance(hint, App) and hint.base == base):
                    raise Err(line, f"cannot tell which {base} '{e[2]}' is: declare the type, as in  let x: {base}[{', '.join(['int'] * len(s.enum_templates[base][0]))}] = {e[2]}")
                enum, tag, _ = s.variant(e[2], hint)
                return s.temp(enum, f"{{ .tag = {tag} }}", line), enum
            t, mut, c = s.lookup(e[2], line)
            if s.par and e[2] in s.par[1]: raise Err(line, f"'{e[2]}' can only be added to (+=) inside this parallel loop")
            if mut and isinstance(t, str) and t in PRIM: return s.temp(t, c, line), t
            return c, t
        if k == 'choice':
            c, t = s.expr(e[2]); s.want(t, 'bool', line, "'if' condition")
            s.n += 1; r = f"t{s.n}"
            mark, got = len(s.out), hint
            for i, branch in enumerate(e[3:5]):
                s.emit(f"if ({c}) {{" if i == 0 else "} else {")
                v, vt = s.expr(branch, got)
                if vt is None: raise Err(line, "a branch of this 'if' has no value")
                if s.owns(vt): raise Err(line, "an 'if' cannot give a list or map as a value; use an if statement")
                if i: s.want(vt, got, line, "both branches of 'if' must have the same type")
                got = vt
                if s.counted(vt): s.retain(vt, v, line)
                s.emit(f"{r} = {v};")
            s.emit("}")
            if isinstance(got, Stored): got = Func(got.args, got.ret)   # only the last branch's type: the others may be parameters
            # the result is declared before the if, now that its type is known
            end = len(s.out)
            if s.counted(got): s.own(got, r, "{0}", line)
            else: s.emit(f"{s.ctype(got, line)} {r};")
            s.out.insert(mark, s.out.pop(end))
            return r, got
        if k == 'pick':   # match used as a value: a match statement whose arms each store one result
            s.n += 1; r = f"t{s.n}"
            mark, was, rest, later = len(s.out), s.giving, s.rest, s.later
            s.giving = [r, hint]
            s.statement(('match', line, e[2], e[3]))
            got = s.giving[1]; s.giving, s.rest, s.later = was, rest, later
            if isinstance(got, Stored): got = Func(got.args, got.ret)   # as for 'if'
            end = len(s.out)
            if s.counted(got): s.own(got, r, "{0}", line)
            else: s.emit(f"{s.ctype(got, line)} {r};")
            s.out.insert(mark, s.out.pop(end))
            return r, got
        if k == 'not':
            c, t = s.expr(e[2]); s.want(t, 'bool', line, "'not'")
            return s.temp('bool', f"!{c}", line), 'bool'
        if k == 'neg':
            if e[2][0] == 'int' and e[2][2] == 2**63: return "INT64_MIN", 'int'   # the one int with no positive form
            c, t = s.expr(e[2])
            if t == 'float': return s.temp(t, f"-{c}", line), t
            s.want(t, 'int', line, "'-'")
            return s.temp(t, f"ox_sub(0, {c}, {line})", line), t
        if k == 'flip':
            c, t = s.expr(e[2])
            if t != 'int': raise Err(line, f"'~' needs an int, got {tname(t)}")
            return s.temp(t, f"~{c}", line), t
        if k == 'bin':
            op = e[2]
            if op == 'in':
                want = s.peek_type(e[4]) if e[3][0] in ('array', 'repeat') else None
                if isinstance(want, tuple) and is_list(want[1]): a, ta = s.new_list(want[1], e[3], line), want[1]   # [1, 2] in rows
                else: a, ta = s.value(e[3], [e[4]])
                b, tb = s.expr(e[4], look=True)
                if is_map(tb):
                    s.want(ta, tb.key, line, "key before 'in'")
                    return s.temp('bool', f"ox_find_{s.ctype(tb, line)}(&{b}, {a}) >= 0", line), 'bool'
                if tb != 'str' and not isinstance(tb, tuple):
                    raise Err(line, f"'in' needs a str, a map, a list or an array, not {tname(tb)}")
                return s.search(b, tb, a, ta, e[3], line, "value before 'in'")
            if op == '+':   # two lists (or a list and an array) joined into a new list
                if e[3][0] in ('array', 'repeat') and e[4][0] not in ('array', 'repeat') and is_list(s.peek_type(e[4])):
                    lt = s.peek_type(e[4]); a, ta = s.new_list(lt, e[3], line), lt
                elif e[3][0] in ('array', 'repeat') and e[4][0] in ('array', 'repeat'):   # [1, 2] + [3]
                    sides = [x for x in (e[3], e[4]) if x[0] == 'repeat' or x[2]]
                    if not sides: raise Err(line, "'[] + []' has no type: write it with a type, like  var xs: [int] = []")
                    kinds = [s.list_of(x) for x in sides]
                    lt = next((t for t in kinds if t[1] == 'float'), kinds[0])
                    a, ta = s.new_list(lt, e[3], line), lt
                else: a, ta = s.expr(e[3])
                if is_list(ta):
                    s.ctype(ta, line); s.n += 1; r = f"t{s.n}"
                    s.own(ta, r, "{0}", line)
                    s.clone(ta, a, r, line)   # before the right side, which may change the left one
                    b, tb = (s.new_list(ta, e[4], line), ta) if e[4][0] in ('array', 'repeat') else s.expr(e[4])
                    if not (isinstance(tb, tuple) and tb[1] == ta[1]): raise Err(line, f"'+' needs a list of {tname(ta[1])} on both sides, got {tname(ta)} and {tname(tb)}" + (": write xs + [item]" if tb == ta[1] else ""))
                    s.append_copies(ta, r, b, tb, line)
                    return r, ta
            # for == the left value must stay as it was while the right one is worked out
            if op != '+': a, ta = s.value(e[3], [e[4]]) if op in ('==', '!=') else s.expr(e[3])
            if op in ('and', 'or'):
                s.want(ta, 'bool', line, f"'{op}'")
                r = s.temp('bool', a, line)
                s.emit(f"if ({'' if op == 'and' else '!'}{r}) {{")
                b, tb = s.expr(e[4]); s.want(tb, 'bool', line, f"'{op}'")
                s.emit(f"{r} = {b}; }}")
                return r, 'bool'
            if op in ('==', '!=') and is_list(ta) and e[4][0] in ('array', 'repeat'):
                b, tb = s.new_list(ta, e[4], line), ta   # xs == []
            elif op in ('==', '!=') and is_map(ta) and e[4][0] == 'map':
                b, tb = s.new_map(ta, e[4], line), ta   # m == {}
            else: b, tb = s.expr(e[4], 'float' if ta == 'float' else ta if s.builds(e[4]) else None)   # x == None
            if tb == 'float' and ta == 'int' and int_literal(e[3]): a, ta = s.expr(e[3], 'float')
            if ta == 'bool' and tb != 'bool' and PREC[op] == 4 and e[3][0] == 'bin' and PREC[e[3][2]] == 4:
                raise Err(line, "comparisons cannot be chained: write  a < b and b < c")
            if op == '*' and {ta, tb} == {'str', 'int'}: raise Err(line, "a str cannot be multiplied: write repeat(s, n)")
            if ta != tb:
                hint = ''
                if op == '+' and 'str' in (ta, tb): hint = ': use str(x), or f"...{x}..."'
                elif {ta, tb} == {'int', 'float'}: hint = ': write float(x) around the int'
                elif {ta, tb} == {'int', 'str'} and any(x[0] == 'index' and s.type_of(x[2]) == 'str' for x in (e[3], e[4])):
                    hint = ': s[i] is a byte number; for one character write s[i..i+1]'
                raise Err(line, f"'{op}' needs matching types, got {tname(ta)} and {tname(tb)}" + hint)
            if isinstance(ta, Func): raise Err(line, "functions cannot be compared")
            if op in BITS:
                if ta != 'int': raise Err(line, f"'{op}' needs int, got {tname(ta)}" + (": use 'and' or 'or' for bool" if ta == 'bool' else ''))
                if op in ('&', '|', '^'): return s.temp(ta, f"{a} {op} {b}", line), ta
                return s.temp(ta, f"{'ox_shl' if op == '<<' else 'ox_shr'}({a}, {b}, {line})", line), ta
            if op in ('==', '!='):
                if ta == 'str': return s.temp('bool', f"{'!' if op == '!=' else ''}ox_str_eq({a}, {b})", line), 'bool'
                if ta in ('int', 'float', 'bool'): return s.temp('bool', f"{a} {op} {b}", line), 'bool'
                same = s.temp('bool', 'true', line)
                s.equal(ta, a, b, same, line)
                return (same if op == '==' else s.temp('bool', f"!{same}", line)), 'bool'
            if ta == 'str' and op == '+': return s.temp('str', f"ox_concat({a}, {b}, {line})", line, True), 'str'
            if ta == 'str' and PREC[op] == 4: return s.temp('bool', f"ox_str_cmp({a}, {b}) {op} 0", line), 'bool'
            if ta not in ('int','float'):
                raise Err(line, f"'{op}' does not work on {tname(ta)}")
            if PREC[op] == 4: return s.temp('bool', f"{a} {op} {b}", line), 'bool'
            if ta == 'float': return s.temp(ta, f"fmod({a}, {b})" if op == '%' else f"{a} {op} {b}", line), ta
            # a positive constant divisor cannot fail, and plain C lets the compiler replace the division
            if op in ('/', '%') and b.startswith('INT64_C(') and b != 'INT64_C(0)': return s.temp(ta, f"{a} {op} {b}", line), ta
            f = {'+':'ox_add','-':'ox_sub','*':'ox_mul','/':'ox_div','%':'ox_mod'}[op]
            return s.temp(ta, f"{f}({a}, {b}, {line})", line), ta
        if k in ('array', 'repeat'):
            eh = hint[1] if isinstance(hint, tuple) else None
            exprs = e[2] if k == 'array' else [e[2]]
            if eh is None and any(x[0] == 'float' for x in exprs): eh = 'float'   # [1, 2.5]
            if k == 'array' and len(exprs) >= 16:
                first = exprs[0]
                et = eh or (first[0] if first[0] in ('int', 'float', 'str', 'bool') else first[2] if first[0] == 'call' and first[2] in s.structs else None)
                table = et and s.table(exprs, et, line)
                if table:
                    t = ('arr', et, len(exprs))
                    r = s.temp(t, "{0}", line)
                    s.emit(f"memcpy({r}.v, {table}, sizeof {table});")
                    return r, t
            items = [s.value(x, exprs[i+1:], eh) for i, x in enumerate(exprs)]
            if not items: raise Err(line, "an empty list needs a type, like  var xs: [int] = []")
            et = items[0][1]
            for _, t in items: s.want(t, et, line, "array item")
            if et is None: raise Err(line, "array item has no value")
            count = len(items) if k == 'array' else e[3]
            if not isinstance(count, int):
                raise Err(line, "an array size must be a number or a constant; for a size known at run time use a list:  var xs: [int] = [0; n]")
            t = ('arr', et, count)
            r = s.temp(t, "{0}", line)
            if k == 'array':
                for i, (c, _) in enumerate(items):
                    s.emit(f"{r}.v[{i}] = {c};")
                    if s.counted(et): s.retain(et, f"{r}.v[{i}]", line)
            else:
                keep = f" ox_retain_{s.ctype(et, line)}(&{r}.v[i]);" if s.counted(et) else ""
                s.emit(f"for (int64_t i = 0; i < {count}; i++) {{ {r}.v[i] = {items[0][0]};{keep} }}")
            return r, t
        if k == 'index':
            a, ta = s.read_str(e[2], e[3]) if s.held_str(e[2]) else s.expr(e[2], look=True)
            if is_set(ta): raise Err(line, SET_INDEX)
            if is_map(ta):
                s.check_index(e)
                at = s.map_at(a, ta, e, line)
                if look and not (isinstance(ta.val, str) and ta.val in PRIM): return f"{a}.vals[{at}]", ta.val
                return s.temp(ta.val, f"{a}.vals[{at}]", line), ta.val
            if not isinstance(ta, tuple) and ta != 'str': raise Err(line, f"cannot index {tname(ta)}")
            s.check_index(e); s.not_negative(e[3], line)
            i, ti = s.expr(e[3]); s.want(ti, 'int', line, "index")
            if ta == 'str': return s.temp('int', f"(unsigned char){a}.p[ox_idx({i}, {a}.len, {line})]", line), 'int'
            data, count = (f"{a}.data", f"{a}.len") if is_list(ta) else (f"{a}.v", ta[2])
            t, at = ta[1], f"ox_idx({i}, {count}, {line})"
            # check_index has made sure nothing changes the container before the part is read
            if look and not (isinstance(t, str) and t in PRIM): return f"{data}[{s.temp('int', at, line)}]", t
            return s.temp(t, f"{data}[{at}]", line), t
        if k == 'slice':
            a, ta = s.read_str(e[2], [e[3], e[4]]) if s.held_str(e[2]) else s.expr(e[2])
            if ta != 'str':
                if not isinstance(ta, tuple): raise Err(line, f"only a str, list or array can be sliced, not {tname(ta)}")
                if s.owns(ta[1]): raise Err(line, f"cannot slice {tname(ta)}: its items hold lists or maps")
                n = root_name(e[2])
                if n is not None and s.changed_by([e[3], e[4]], n): raise Err(line, f"'{n}' is changed by its own slice bounds")
            i, ti = s.expr(e[3]); s.want(ti, 'int', line, "slice start")
            end = f"{a}.len" if ta == 'str' or is_list(ta) else str(ta[2])
            j, tj = (end, 'int') if e[4] is None else s.expr(e[4]); s.want(tj, 'int', line, "slice end")
            if ta == 'str': return s.temp('str', f"ox_slice({a}, {i}, {j}, {line})", line), 'str'
            data, count = (f"{a}.data", f"{a}.len") if is_list(ta) else (f"{a}.v", ta[2])
            s.emit(f"if ({i} < 0 || {j} < {i} || {j} > {count}) ox_die_slice({i}, {j}, {count}, {line});")
            return s.copy_items(('list', ta[1]), f"{data} + {i}", f"{j} - {i}", line), ('list', ta[1])
        if k == 'field':
            a, ta = s.expr(e[2], look=True)
            t = s.field(ta, e[3], line)
            if isinstance(t, str) and t in PRIM: return s.temp(t, f"{a}.f_{e[3]}", line), t
            # a result taken from an element is still a copy, unless the caller only looks into it
            if not look and indexed(e[2]): return s.temp(t, f"{a}.f_{e[3]}", line), t
            return f"{a}.f_{e[3]}", t
        wanted = e is s.unpacking
        c, t = s.call(e, hint)
        if isinstance(t, Several) and not wanted:
            raise Err(line, f"'{e[2]}' returns {len(t.items)} values: take them with  let {', '.join('abcdefgh'[:len(t.items)])} = {e[2]}(...)")
        return c, t

    def try_(s, e, line):
        """try f(): the value of the first variant, or return the second from this function.
        It works on any generic enum shaped like Result[T, E] { Ok(T), Err(E) } or Option[T] { Some(T), None }."""
        if s.par: raise Err(line, "'try' can return, so it cannot be used in a parallel loop")
        c, t = s.expr(e)
        shape = s.enum_templates[t.base][1] if isinstance(t, App) and t.base in s.enum_templates else []
        if len(shape) != 2 or len(shape[0][1]) != 1 or len(shape[1][1]) > 1:
            raise Err(line, f"'try' needs a Result or an Option, not {tname(t)}")
        good, bad = shape[0][0], shape[1][0]
        ok, err = s.variant(good, t)[2][0], s.variant(bad, t)[2]
        r = s.ret
        if not (isinstance(r, App) and r.base == t.base and s.variant(bad, r)[2] == err):
            what = f"{t.base}[..., {tname(err[0])}]" if err else f"{t.base}[...]"
            raise Err(line, f"'try' returns {bad} from this function, so it must be declared  -> {what}")
        if s.owns(t):
            if not s.fresh(e): raise Err(line, f"'try' takes the value out, and {tname(t)} holds a list: use it on a call, or use match")
        else: c = s.temp(t, c, line)
        def part(pt, variant):
            src = f"{c}.u.v_{variant.replace('.', '$')}.a0"
            if not s.owns(pt): return ('done', line, src, pt)
            s.n += 1; held = f"t{s.n}"
            s.own(pt, held, s.take(pt, src, line), line)
            return ('moved', line, held, pt)
        s.emit(f"if ({c}.tag != 0) {{")
        s.stmt(('return', line, ('call', line, bad, [part(err[0], bad)]) if err else ('var', line, bad)))
        s.emit("}")
        value = part(ok, good)
        if s.owns(ok): return value[2], ok
        return s.temp(ok, value[2], line), ok

    def copy_items(s, t, src, count, line):
        """A new list holding 'count' plain items starting at src, owned by a temporary."""
        s.ctype(t, line); s.n += 1; r = f"t{s.n}"; i = f"i{s.n}"
        s.own(t, r, "{0}", line)
        s.emit(f"{r}.data = ox_list_alloc({count}, sizeof *{r}.data, {line}); {r}.len = {r}.cap = {count};")
        keep = f" ox_retain_{s.ctype(t[1], line)}(&{r}.data[{i}]);" if s.counted(t[1]) else ""
        s.emit(f"for (int64_t {i} = 0; {i} < {r}.len; {i}++) {{ {r}.data[{i}] = ({src})[{i}];{keep} }}")
        return r

    def field(s, ta, f, line):
        if isinstance(ta, str) and ta in s.structs:
            for n, t in s.structs[ta][0]:
                if n == f: return t
        hint = ": write len(x)" if f in ('length', 'size', 'len', 'count') and (ta == 'str' or isinstance(ta, tuple) or is_map(ta)) else ""
        if not hint and isinstance(ta, str) and ta in s.structs: hint = did_you_mean(f, [n for n, _ in s.structs[ta][0]])
        raise Err(line, f"{tname(ta)} has no field '{f}'{hint}")

    def move_in(s, e, movable, line):
        """In a new value such as Node(name, [left, right]), a variable that owns memory, is used once and is about
        to be replaced or go away (movable says which) is moved in instead of copied."""
        def walk(x):
            if x[0] == 'var' and movable(x[2]) and uses(e, x[2]) == 1:
                c, t = s.lookup(x[2], x[1])[2], s.lookup(x[2], x[1])[0]
                s.n += 1; held = f"t{s.n}"
                s.own(t, held, s.take(t, c, line), line)
                return ('moved', x[1], held, t)
            return build(x)
        def build(x):
            if x[0] == 'array': return ('array', x[1], [walk(a) for a in x[2]])
            if x[0] == 'call' and (x[2] in s.structs or x[2] in s.templates or x[2] in s.variants): return ('call', x[1], x[2], [walk(a) for a in x[3]])
            return x
        return build(e)

    def move_last_use(s, item):
        """item, on its way into a list or a new value: a variable of this block that owns memory and is never
        named again moves in, so it needs no copy()."""
        later = getattr(s, 'later', None)
        if item[0] != 'var' or not later: return item
        body, i, _ = later
        here, n = body[i], item[2]
        # only statements that run once: a loop's condition would find the variable empty the second time
        if here[0] not in ('expr', 'let', 'assign', 'return') or not any(x is item for x in nodes(here)): return item
        found = s.scopes[-1].get(n)
        if not (found and s.owns(found[0]) and found[2].startswith('o_') and uses(here, n) == 1
                and n not in s.reading and n not in s.parts and n not in s.borrows.values()
                and not s.statements_using(n)
                # declared earlier in this block (statements_using has filled the index), and no anonymous function
                # from here on: its body is not part of the statement, so it could use the variable unseen
                and later[2].get(('let', n), i) < i and later[2].get('lambda', -1) < i): return item
        t, _, c = found
        s.n += 1; held = f"t{s.n}"
        s.own(t, held, s.take(t, c, item[1]), item[1])
        return ('moved', item[1], held, t)

    def fresh(s, e):
        """True if e builds a new value, which can be moved into place."""
        return e[0] in ('moved', 'call', 'try', 'slice', 'bin') or (e[0] == 'var' and e[2] in s.variants)

    def put(s, t, l, item, later=()):
        """Append one expression to the list l. Values that own memory move in, so they must be new."""
        if is_list(t[1]) and item[0] in ('array', 'repeat'):
            s.push_c(t, l, s.new_list(t[1], item, item[1]), item[1]); return
        if is_map(t[1]) and item[0] == 'map':
            s.push_c(t, l, s.new_map(t[1], item, item[1]), item[1]); return
        c, vt = s.value(item, later, t[1])
        s.want(vt, t[1], item[1], "list item")
        if s.owns(vt) and not s.fresh(item): s.no_copy(vt, item[1])
        s.push_c(t, l, c, item[1])

    def push_c(s, t, l, c, line, at=None):
        """Puts c at the end of the list l, or before position 'at'."""
        cl = s.ctype(t, line)
        if s.counted(t[1]): s.retain(t[1], c, line)
        s.emit(f"ox_push_{cl}(&{l}, {c});" if at is None else f"ox_insert_{cl}(&{l}, {at}, {c}, {line});")
        if s.owns(t[1]): s.emit(f"{c} = ({s.ctype(t[1], line)}){{0}};")

    def new_list(s, t, e, line):
        """A new list built from [a, b, c] or [x; n], owned by a temporary."""
        s.n += 1; r = f"t{s.n}"
        s.own(t, r, "{0}", line)
        s.fill(t, r, e, line)
        return r

    def initializer(s, e, t):
        """e as a C initializer, if it is a literal of type t or a struct built only from literals. Otherwise None."""
        if t in ('int', 'float', 'bool'): return s.expr(e)[0] if e[0] == t else None
        if t == 'str':   # a literal str is not counted, so it can sit in a table
            if e[0] != 'str' or os.environ.get('OXY_HEAP_STRINGS'): return None
            return s.expr(e)[0][len('(ox_str)'):]
        if not (isinstance(t, str) and t in s.structs and e[0] == 'call' and e[2] == t): return None
        fields, args = s.structs[t][0], e[3]
        if len(args) != len(fields): return None
        # named values must be in the declared order; otherwise the usual path reports it
        if any(written != fields[i][0] for i, (written, _) in getattr(args, 'names', {}).items()): return None
        s.ctype(t, e[1])
        parts = [s.initializer(x, ft) for x, (_, ft) in zip(args, fields)]
        return None if None in parts else '{' + ', '.join(parts) + '}'

    def table(s, items, t, line):
        """The name of a static C table holding a long written list of constants, or None.
        One statement per item is very slow to compile."""
        if len(items) < 16: return None
        values = []
        for x in items:
            value = s.initializer(x, t)
            if value is None: return None
            values.append(value)
        s.n += 1; k = f"k{s.n}"
        s.emit(f"static const {s.ctype(t, line)} {k}[] = {{{', '.join(values)}}};")
        return k

    def fill(s, t, l, e, line):
        """Puts the items of [a, b, c] or [x; n] into the empty list l."""
        if e[0] == 'array':
            items = e[2]
            k = s.table(items, t[1], line)
            if k:
                s.emit(f"{l}.data = ox_list_alloc({len(items)}, sizeof *{l}.data, {line}); {l}.len = {l}.cap = {len(items)};")
                s.emit(f"memcpy({l}.data, {k}, sizeof {k});")
                return
            # only a named value can be changed by a later item; slicing for every item would be quadratic
            for i, x in enumerate(items): s.put(t, l, x, () if root_name(x) is None else items[i+1:])
            return
        _, _, item, count = e
        if isinstance(count, int): count = ('int', line, count)
        s.n += 1; i = f"i{s.n}"
        if is_list(t[1]) and item[0] in ('array', 'repeat'):   # [[0; w]; h]: a separate new list each time
            n, nt = s.expr(count); s.want(nt, 'int', line, "repeat count")
            s.emit(f"{l}.data = ox_list_alloc({n}, sizeof *{l}.data, {line}); {l}.len = {l}.cap = {n};")
            s.emit(f"if ({n}) memset({l}.data, 0, (size_t){n} * sizeof *{l}.data);")
            s.emit(f"for (int64_t {i} = 0; {i} < {n}; {i}++) {{")
            s.fill(t[1], f"{l}.data[{i}]", item, line)
            s.emit("}")
            return
        c, vt = s.value(item, [count], t[1])
        s.want(vt, t[1], line, "list item")
        if s.owns(vt): raise Err(line, f"[x; n] would copy {tname(vt)}, which holds a list; write the list inside the brackets, as in [[0; w]; h], or push them one at a time")
        n, nt = s.expr(count); s.want(nt, 'int', line, "repeat count")
        et = s.ctype(t[1], line)
        keep = f" ox_retain_{et}(&{l}.data[i]);" if s.counted(t[1]) else ""
        s.emit(f"{l}.data = ox_list_alloc({n}, sizeof *{l}.data, {line}); {l}.len = {l}.cap = {n};")
        s.emit(f"for (int64_t i = 0; i < {n}; i++) {{ {l}.data[i] = {c};{keep} }}")

    def clone(s, t, src, dst, line):
        """Emits C that makes dst a separate copy of src, all the way down. dst holds nothing yet."""
        if isinstance(t, str) and src != '(*from)' and t in s.inside(t):   # a type that holds itself needs a function
            cl = s.ctype(t, line)
            name = s.helper('clone', t, line, f"const {cl} *from, {cl} *to", lambda: s.clone(t, '(*from)', '(*to)', line))
            s.emit(f"{name}(&{src}, &{dst});")
        elif not s.owns(t):
            s.emit(f"{dst} = {src};")
            if s.counted(t): s.retain(t, dst, line)
        elif is_list(t):
            s.n += 1; i = f"i{s.n}"
            s.emit(f"{dst}.data = ox_list_alloc({src}.len, sizeof *{dst}.data, {line}); {dst}.len = {dst}.cap = {src}.len;")
            s.emit(f"for (int64_t {i} = 0; {i} < {src}.len; {i}++) {{")
            s.clone(t[1], f"{src}.data[{i}]", f"{dst}.data[{i}]", line); s.emit("}")
        elif is_map(t):
            s.n += 1; i, v = f"i{s.n}", f"v{s.n}"
            cl = s.ctype(t, line)
            s.emit(f"{dst} = ({cl}){{0}};")
            s.emit(f"for (int64_t {i} = 0; {i} < {src}.used; {i}++) {{ if ({src}.dead[{i}]) continue;")
            if s.owns(t.val):   # the new value moves into the new map
                s.emit(f"{s.ctype(t.val, line)} {v};"); s.clone(t.val, f"{src}.vals[{i}]", v, line)
            else: v = f"{src}.vals[{i}]"   # set() takes its own reference
            s.emit(f"ox_set_{cl}(&{dst}, {src}.keys[{i}], {v}, {line}); }}")
        elif t in s.structs:
            s.emit(f"{dst} = {src};")
            for f, ft in s.structs[t][0]:
                if s.drops(ft): s.clone(ft, f"{src}.f_{f}", f"{dst}.f_{f}", line)
        else:
            s.emit(f"{dst} = {src};")
            for tag, (v, types) in enumerate(s.enums[t][0]):
                held = [(f"u.v_{v.replace('.', '$')}.a{i}", pt) for i, pt in enumerate(types) if s.drops(pt)]
                if not held: continue
                s.emit(f"if ({src}.tag == {tag}) {{")
                for slot, pt in held: s.clone(pt, f"{src}.{slot}", f"{dst}.{slot}", line)
                s.emit("}")

    def equal(s, t, a, b, same, line):
        """Emits C that makes 'same' false if the values a and b of type t differ."""
        if isinstance(t, str) and (a, b) != ('(*x)', '(*y)') and t in s.inside(t):
            def body():
                s.emit("bool same = true;"); s.equal(t, '(*x)', '(*y)', 'same', line); s.emit("return same;")
            cl = s.ctype(t, line)
            name = s.helper('same', t, line, f"const {cl} *x, const {cl} *y", body)
            s.emit(f"if ({same} && !{name}(&{a}, &{b})) {same} = false;")
        elif t in ('int', 'float', 'bool'): s.emit(f"if ({a} != {b}) {same} = false;")
        elif t == 'str': s.emit(f"if (!ox_str_eq({a}, {b})) {same} = false;")
        elif is_map(t):   # the same keys with equal values, in any order
            cl = s.ctype(t, line)
            s.n += 1; i, at = f"i{s.n}", f"at{s.n}"
            s.emit(f"if ({a}.len != {b}.len) {same} = false;")
            s.emit(f"for (int64_t {i} = 0; {same} && {i} < {a}.used; {i}++) {{")
            s.emit(f"if ({a}.dead[{i}]) continue;")
            s.emit(f"int64_t {at} = ox_find_{cl}(&{b}, {a}.keys[{i}]);")
            s.emit(f"if ({at} < 0) {{ {same} = false; break; }}")
            s.equal(t.val, f"{a}.vals[{i}]", f"{b}.vals[{at}]", same, line); s.emit("}")
        elif isinstance(t, tuple):
            s.n += 1; i = f"i{s.n}"
            if is_list(t): s.emit(f"if ({a}.len != {b}.len) {same} = false;")
            data, count = ('data', f"{a}.len") if is_list(t) else ('v', t[2])
            s.emit(f"for (int64_t {i} = 0; {same} && {i} < {count}; {i}++) {{")
            s.equal(t[1], f"{a}.{data}[{i}]", f"{b}.{data}[{i}]", same, line); s.emit("}")
        elif t in s.structs:
            for f, ft in s.structs[t][0]: s.equal(ft, f"{a}.f_{f}", f"{b}.f_{f}", same, line)
        elif t in s.enums:
            s.emit(f"if ({a}.tag != {b}.tag) {same} = false;")
            for tag, (v, types) in enumerate(s.enums[t][0]):
                if not types: continue
                s.emit(f"if ({same} && {a}.tag == {tag}) {{")
                for i, pt in enumerate(types):
                    slot = f"u.v_{v.replace('.', '$')}.a{i}"
                    s.equal(pt, f"{a}.{slot}", f"{b}.{slot}", same, line)
                s.emit("}")
        elif t in s.handles: s.emit(f"if ({a} != {b}) {same} = false;")
        else: raise Err(line, f"cannot compare {tname(t) if t else 'a call that returns no value'}")

    def show(s, t, c, out, line, verb='print', inside=False, buf=False):
        """Emits C that writes the value c. Inside a list, struct and so on, strings are quoted.
        out is a FILE *, or with buf an ox_sb * that collects the text for str()."""
        def text(x): s.emit(f'ox_sb_lit({out}, "{x}");' if buf else f'fputs("{x}", {out});')
        def sep(test): s.emit(f"if ({test}) {{"); text(', '); s.emit("}")
        def part(t, c): s.show(t, c, out, line, verb, True, buf)
        if isinstance(t, Func): raise Err(line, "a function cannot be printed: call it")
        if t in s.handles: raise Err(line, f"a {t} handle cannot be printed")
        def parts(items):
            for i, (pt, pc) in enumerate(items):
                if i: text(', ')
                part(pt, pc)
        if isinstance(t, str) and c != '(*p)' and t in s.inside(t):
            name = s.helper('tostr' if buf else 'show', t, line, f"const {s.ctype(t, line)} *p, {'ox_sb' if buf else 'FILE'} *f", lambda: s.show(t, '(*p)', 'f', line, verb, True, buf))
            s.emit(f'{name}(&{c}, {out});')
        elif t == 'int': s.emit(f'ox_sb_int({out}, {c});' if buf else f'ox_put_int({c}, {out});')
        elif t == 'float': s.emit(f'ox_sb_float({out}, {c});' if buf else f'ox_put_float({c}, {out});')
        elif t == 'bool': s.emit(f'if ({c}) {{'); text('true'); s.emit('} else {'); text('false'); s.emit('}')
        elif t == 'str' and buf: s.emit(f'ox_sb_quoted({out}, {c});' if inside else f'ox_sb_add({out}, {c}.p, (size_t){c}.len);')
        elif t == 'str': s.emit(f'ox_quote({c}, {out});' if inside else f'fwrite({c}.p, 1, (size_t){c}.len, {out});')
        elif isinstance(t, tuple):
            s.n += 1; i = f"i{s.n}"
            data, count = (f"{c}.data", f"{c}.len") if is_list(t) else (f"{c}.v", t[2])
            text('['); s.emit(f"for (int64_t {i} = 0; {i} < {count}; {i}++) {{"); sep(i)
            part(t[1], f"{data}[{i}]"); s.emit("}"); text(']')
        elif is_map(t):
            s.n += 1; i = f"i{s.n}"
            text('{'); s.emit(f"for (int64_t {i} = 0, f{i} = 1; {i} < {c}.used; {i}++) {{ if ({c}.dead[{i}]) continue;"); sep(f"!f{i}"); s.emit(f"f{i} = 0;")
            part(t.key, f"{c}.keys[{i}]")
            if not is_set(t): text(': '); part(t.val, f"{c}.vals[{i}]")
            s.emit("}"); text('}')
        elif t in s.structs:
            text((t.base if isinstance(t, App) else t) + '('); parts([(ft, f"{c}.f_{f}") for f, ft in s.structs[t][0]]); text(')')
        elif t in s.enums:
            for tag, (v, types) in enumerate(s.enums[t][0]):
                s.emit(f"if ({c}.tag == {tag}) {{"); text(v)
                if types:
                    text('('); parts([(pt, f"{c}.u.v_{v.replace('.', '$')}.a{i}") for i, pt in enumerate(types)]); text(')')
                s.emit("}")
        else: raise Err(line, f"cannot {verb} {tname(t) if t else 'a call that returns no value'}")

    def reads_field(s, a):
        """h.on_click, as opposed to file.name of an imported file."""
        return a[0] == 'field' and not (a[2][0] == 'var' and not s.local(a[2][2], a[1]))

    def stored_function(s, a, want, line):
        """The value of a function field. A parameter or variable may hold an anonymous function, which must not
        outlive the variables it uses, so only your own function's name or another function field is accepted."""
        n = key_name(a)
        found = n is not None and s.local(n, line)
        if s.reads_field(a) or found and isinstance(found[0], Stored): c, t = s.expr(a)
        elif n is None or found or 'lambda$' in n:
            raise Err(line, "a function field takes the name of one of your functions, another function field, or a let that holds one")
        else: c, t = s.func_value(a, want, line)
        s.want(t, want, line, "function field")
        return c, t

    def builtin_function(s, n, line):
        """The built-in n passed as a function, as in words.map(upper): the same as  fn(x) { return upper(x) }."""
        s.n += 1
        name = f"lambda${int(line)}_900{s.n}"   # like the parser's names, so errors call it an anonymous function
        s.fns[name], s.var_params[name] = ([('ox_x', None)], None, [('return', line, ('call', line, n, [('var', line, 'ox_x')]))], line), set()
        LAMBDA_NAMES[name] = set()
        return name

    def func_value(s, a, want, line, unbound=()):
        """An argument for a parameter of function type: your own function's name, or such a parameter passed on."""
        if s.reads_field(a): return s.expr(a)
        n = key_name(a)
        if n is None: raise Err(line, f"pass the name of a function here, one of type {want}")
        if s.local(n, line): return s.expr(a)
        full = n if '.' in n else s.prefix + n
        if full not in s.fns and n in AS_VALUE and s.builtin(n) and len(want.args) == 1 and want.ret is not None:
            full = s.builtin_function(n, line)   # words.map(int)
        if full not in s.fns: raise Err(line, f"'{n}' is not one of your functions: pass the name of one of type {want}" + did_you_mean(n, s.fns))
        if 'lambda$' in full:
            fn, env, t = s.closure(full, line, want, unbound)
            return f"(({s.ctype(t, line)}){{{fn}, {env}}})", t
        params, ret = s.fns[full][0], s.fns[full][1]
        if full in s.generics: raise Err(line, f"'{n}' is generic: pass an ordinary function that calls it")
        if s.var_params[full]: raise Err(line, f"'{n}' has a 'var' parameter, so it cannot be passed as a function value")
        if isinstance(ret, Several) or any(isinstance(t, Func) for _, t in params):
            raise Err(line, f"'{n}' returns several values or takes a function, so it cannot be passed as a function value")
        t = Func([t for _, t in params], ret)
        return f"(({s.ctype(t, line)}){{{s.thunk(full, line)}, 0}})", t

    def thunk(s, n, line):
        """A named function passed as a value takes the unused captures pointer like any other function value."""
        name = 'th_' + n.replace('.', '$')
        if n not in s.thunks:
            params, ret = s.fns[n][0], s.fns[n][1]
            ps = ''.join(f", const {s.ctype(t, line)} *a{i}" if s.byref(t, line) else f", {s.ctype(t, line)} a{i}" for i, (_, t) in enumerate(params))
            call = f"fn_{n.replace('.', '$')}({', '.join(f'a{i}' for i in range(len(params)))})"
            s.thunks[n] = f"static {s.ctype(ret, line)} {name}(const void *e{ps}) {{ (void)e; {'' if ret is None else 'return '}{call}; }}"
        return name

    def closure(s, n, line, want, unbound=()):
        """Compiles the anonymous function n for the function being compiled now, which decides the types of the
        variables it uses. Types it leaves out come from want, the type wanted where it is passed; unbound names
        the type parameters in want that are not known yet. Returns its C name, at this spot a pointer to the
        values it uses (or 0), and its type."""
        key = (n, s.frame)
        if key not in s.closures:
            params, ret, body, at = s.fns[n]
            if any(t is None for _, t in params):
                if len(params) != len(want.args): raise Err(at, f"the function wanted here takes {nvalues(len(want.args))}, not {len(params)}")
                for (p, t), w in zip(params, want.args):
                    if t is None and type_names(w) & set(unbound): raise Err(at, f"cannot tell the type of '{p}' here: write it, as in  {p}: int")
                params = [(p, w if t is None else t) for (p, t), w in zip(params, want.args)]
            if ret is None and want.ret is not None:
                ret = 'infer' if type_names(want.ret) & set(unbound) else want.ret
            new = f"{n}$${len(s.closures) + 1}"
            s.fns[new], s.var_params[new] = (params, ret, body, at), set()
            cname = 'fn_' + new.replace('.', '$')
            saved = s.out, s.scopes, s.caps, s.outer, s.ret, s.loops, s.par, s.unpacking, s.items, s.reading, s.frame, s.borrows, s.parts
            s.outer = (s.scopes, s.caps, s.outer)
            s.out, s.scopes, s.caps, s.ret, s.loops, s.par, s.unpacking, s.items, s.reading = [], [{}], {}, ret, 0, None, None, {}, {}
            s.frame = len(s.closures) + 1
            s.borrows, s.parts = {}, {}
            line_was, s.at = s.at, at
            traced, s.traced = s.traced, False
            s.closures[key] = None
            try:
                for p, t in params: s.declare(p, t, False, at, s.byref(t, at))
                s.block(body)
                if ret == 'infer':
                    if s.ret == 'infer': raise Err(at, "this anonymous function must return a value: write 'return' before it")
                    ret = s.ret
                    s.fns[new] = (params, ret, body, at)
                if ret is not None:
                    if not returns(body, {n for n in ('exit', 'panic') if s.builtin(n)}):
                        raise Err(at, "this anonymous function does not return a value on every path" + (": to return the last value, write 'return' before it" if body and body[-1][0] == 'expr' else ''))
                    s.emit('ox_die("unreachable", 0);')
                code, caps = s.out, s.caps
            finally:
                s.out, s.scopes, s.caps, s.outer, s.ret, s.loops, s.par, s.unpacking, s.items, s.reading, s.frame, s.borrows, s.parts = saved
                s.at, s.traced = line_was, traced
            proto = s.prototype(new)
            proto = proto.replace('(void)', '(const void *o_vp)') if not params else proto.replace('(', '(const void *o_vp, ', 1)
            env = 'E_' + new.replace('.', '$')
            if caps:
                s.types.append(f"typedef struct {{ {' '.join(f'{s.ctype(t, at)} {chr(42) if ref else str()}c_{v};' for v, (t, _, ref) in caps.items())} }} {env};")
            s.protos.append(proto)
            s.bodies += [*([f'\x01{int(at)}'] if s.debug else []), proto + ' {', f'const {env} *o_env = o_vp;' if caps else '(void)o_vp;', *code, '}', *(['\x010'] if s.debug else [])]
            s.closures[key] = cname, env, caps, Func([t for _, t in params], ret)
        cname, env, caps, ft = s.closures[key]
        if not caps: return cname, '0', ft
        s.n += 1; var = f"t{s.n}"
        vals = [f'({s.ctype(t, 0)} *)&({c})' if ref else c for t, c, ref in caps.values()]
        s.emit(f"{env} {var} = {{{', '.join(vals)}}};")
        return cname, '&' + var, ft

    def captured(s, n):
        """The variables that the anonymous function n used, as compiled for the current function."""
        return s.closures[n, s.frame][2] if (n, s.frame) in s.closures else {}

    def call_value(s, c, t, name, args, line):
        if s.par: raise Err(line, f"'{name}' is a function value, which cannot be called inside a parallel loop")
        if len(args) != len(t.args): raise Err(line, f"'{name}' takes {nvalues(len(t.args))}, got {len(args)}")
        vals = []
        for i, (a, want) in enumerate(zip(args, t.args)):
            if is_list(want) and a[0] in ('array', 'repeat'): v, vt = s.new_list(want, a, line), want
            else: v, vt = s.value(a, args[i+1:], want)
            s.want(vt, want, line, f"value {i + 1} of '{name}'")
            vals.append('&' + v if s.byref(vt, line) else v)
        out = f"{c}.f({', '.join([c + '.e', *vals])})"
        if t.ret is None: s.emit(out + ';'); return '', None
        if s.owns(t.ret):
            s.n += 1; r = f"t{s.n}"
            s.own(t.ret, r, out, line)
            return r, t.ret
        return s.temp(t.ret, out, line, True), t.ret

    def view(s, c, t, line):
        """The fixed array c seen as a list, for a parameter that cannot change or keep it. It is never freed."""
        lt = ('list', t[1]); cl = s.ctype(lt, line)
        s.n += 1; r = f"t{s.n}"
        s.emit(f"{cl} {r} = {{ ({c}).v, {t[2]}, {t[2]} }};")
        return r, lt

    def instance(s, name, args, line):
        """A call to a generic function: works out its types from the arguments and returns the name of the
        copy made for them, with the arguments that were evaluated on the way."""
        names, (params, ret, body, at), changes = s.generics[name], s.fns[name], s.var_params[name]
        if len(args) != len(params): raise Err(line, f"'{name}' takes {nvalues(len(params))}, got {len(args)}")
        bound, new = {}, list(args)
        for i in changes:   # checked on the arguments as written, before they are evaluated
            root = args[i]
            while root[0] in ('field', 'index'): root = root[2]
            if root[0] != 'var': raise Err(line, f"'{name}' changes this value, so pass a variable")
            if any(j != i and mentions(b, root[2]) for j, b in enumerate(args)):
                raise Err(line, f"'{root[2]}' is changed by '{name}', so it cannot also appear in another argument")
        for i, (a, (pn, pt)) in enumerate(zip(args, params)):
            if isinstance(pt, Func): continue
            want = None if type_names(pt) & (set(names) - set(bound)) else substitute(pt, bound)
            if i in changes: t = s.place_type(a)
            elif (is_list(pt) or want is not None and is_list(want)) and a[0] in ('array', 'repeat'):
                if not want and a[0] == 'array' and not a[2]: raise Err(line, "an empty list needs a type, like  var xs: [int] = []")
                t = want or s.list_of(a)
                new[i] = ('done', line, s.new_list(t, a, line), t)
            else:
                v, t = s.value(a, args[i+1:], want)
                new[i] = ('done', line, v, t)
            unify(pt, t, names, bound)
        for a, (pn, pt) in zip(args, params):
            if isinstance(pt, Func): unify(pt, s.func_value(a, substitute(pt, bound), line, set(names) - set(bound))[1], names, bound)
        for n in names:
            if n not in bound: raise Err(line, f"cannot tell what type {n} is in this call of '{name}'")
        if name == '$.filter' and 'OxT' in bound and s.owns(bound['OxT']):
            raise Err(line, "filter() copies the items it keeps, so it cannot take items that hold lists or maps: loop and push copy(x)")
        if name in ('$.min_by', '$.max_by'):
            if bound['OxK'] not in ('int', 'float', 'str'): raise Err(line, f"{name[2:]}() needs a function that returns int, float or str, not {tname(bound['OxK'])}")
            s.emit(f'if ({new[0][2]}.len == 0) ox_die("{name[2:]}() of an empty list", {line});')   # names the caller's line
            if not s.owns(bound['OxT']):   # a plain item is returned as it is: copy() is only for values holding lists or maps
                last = body[-1]
                body = [*body[:-1], (*last[:2], last[2][3][0])]
        key = (name, *(bound[n] for n in names))
        if key not in s.made:
            if len(s.made) >= 200 or any(len(tname(bound[n])) > 80 for n in names): raise Err(line, f"'{name}' needs too many copies: does it call itself with an ever larger type?")
            new_name = s.made[key] = f"{name}$${len(s.made) + 1}"
            params = [(p, substitute(t, bound)) for p, t in params]
            ret = substitute(ret, bound)
            entry = (params, ret, substitute_body(body, bound), at)
            if isinstance(ret, Several):
                for t in ret.items: s.ctype(t, line)
                s.everything[1][ret] = s.structs[ret] = ([(str(i), t) for i, t in enumerate(ret.items)], at)
            s.everything[0][new_name] = s.fns[new_name] = entry
            s.var_params[new_name] = changes
            if name in s.serial: s.serial[new_name] = s.serial[name]
            what = ', '.join(f"{n} = {tname(bound[n])}" for n in names)
            s.queue.append((new_name, s.prototype(new_name), f"in {name} with {what}", [bound[n] for n in names]))
        return s.made[key], new

    def builds(s, e):
        """True if e builds a generic struct or enum, so it needs to be told the type that is wanted."""
        if e[0] == 'var': return s.generic_variant(e[2])
        return e[0] == 'call' and (e[2] in s.templates or s.generic_variant(e[2]))

    def construct(s, name, args, line, want):
        """Stack([1]) or Some(1): the type parameters come from the declared type if there is one, else from the values."""
        base = name
        if name in s.templates: names, fields, _ = s.templates[name]
        else:
            base, tag, types = s.variants[name]
            names, fields = s.enum_templates[base][0], [(None, t) for t in types]
            if not fields: raise Err(line, f"write '{name}' without ()")
        if isinstance(want, App) and want.base == base: return want, args
        if len(args) != len(fields): raise Err(line, f"'{name}' takes {nvalues(len(fields))}, got {len(args)}")
        bound, new = {}, list(args)
        for i, (a, (_, ft)) in enumerate(zip(args, fields)):
            want = None if type_names(ft) & (set(names) - set(bound)) else substitute(ft, bound)
            # a written list given as a T, as in Box([1]), makes a list that can grow, not a fixed array
            open_list = ft in names and (ft not in bound or is_list(bound[ft])) and (a[0] == 'repeat' or a[0] == 'array' and a[2])
            if (is_list(ft) or open_list) and a[0] in ('array', 'repeat'):
                if not want and a[0] == 'array' and not a[2]: raise Err(line, f"cannot tell what is in this empty list: declare the type, as in  var x: {base}[int] = {name}(...)")
                t = want or s.list_of(a)
                c = s.new_list(t, a, line)
            elif is_map(ft) and a[0] == 'map':
                if not want: raise Err(line, f"cannot tell what is in this map: declare the type of the {name}")
                t, c = want, s.new_map(want, a, line)
            else:
                c, t = s.value(a, args[i+1:], want)
                if t is not None and s.owns(t) and not s.fresh(a): s.no_copy(t, line)
            new[i] = ('moved', line, c, t)
            unify(ft, t, names, bound)
        for n in names:
            if n not in bound: raise Err(line, f"cannot tell what type {n} is: declare it, as in  var x: {base}[{', '.join(['int'] * len(names))}] = {name}(...)")
        return App(base, [bound[n] for n in names]), new

    def fill_fields(s, name, args, line):
        """The values of a constructor, one per field: checks the names written and puts in the defaults.
        Names never reorder anything, so they come in the declared order; a field with a default may be left out."""
        names = args.names if isinstance(args, Args) else {}
        if name in s.templates: fields = s.templates[name][1]
        elif name in s.structs: fields = s.structs[name][0]
        elif names: raise Err(line, f"only a struct can be built with names: give the values in order, as in {name}(a, b)")
        else: return args
        defaults = getattr(fields, 'defaults', {})
        if not names and not defaults: return args
        order, out, used = [f for f, _ in fields], [], 0
        for field, at in names.values():
            if field not in order: raise Err(at, f"{name} has no field '{field}' (its fields are {', '.join(order)})")
        for i, field in enumerate(order):
            if used < len(args):
                written, at = names.get(used, (field, line))
                if written == field: out.append(args[used]); used += 1; continue
                if order.index(written) < i: raise Err(at, f"'{written}' is out of order: fields are given as declared, {', '.join(order)}")
            if field not in defaults:
                later = next((at for written, at in names.values() if written == field), None)
                if later is not None: raise Err(later, f"'{field}' is out of order: fields are given as declared, {', '.join(order)}")
                raise Err(line, f"{name} needs a value for '{field}'")
            s.fixed_value(defaults[field])
            out.append(defaults[field])
        if used < len(args):
            if used in names:
                field, at = names[used]
                raise Err(at, f"'{field}' is out of order: fields are given as declared, {', '.join(order)}")
            raise Err(line, f"'{name}' takes {nvalues(len(order))}, got {len(args)}")
        return out

    def fixed_value(s, e):
        """A default is copied into each constructor, so it must mean the same everywhere: no variables or functions."""
        kind = e[0]
        if kind in ('int', 'float', 'str', 'bool') or kind == 'array' and not e[2] or kind == 'map' and not e[2]: return
        if kind == 'neg' and e[2][0] in ('int', 'float'): return
        if kind == 'var' and (e[2] in s.consts or e[2] in s.variants): return
        if kind == 'call' and (e[2] in s.structs or e[2] in s.templates or e[2] in s.variants):
            for x in e[3]: s.fixed_value(x)
            return
        raise Err(e[1], "a field's default must be a fixed value: a number, str, bool, constant, enum variant, struct, [] or {}")

    def extern(s, proto, params, ret, node):
        """A function that hands its values to a C function. The C compiler checks them against the header."""
        _, line, header, lib, name = node
        if any(t not in PRIM and t not in s.handles for t in [t for _, t in params] + ([ret] if ret is not None else [])):
            raise Err(line, "a C function can only take and return int, float, bool, str and 'extern' types for now")
        s.includes[header] = True
        if lib:
            if lib.endswith('.c') and not os.path.isfile(os.path.join(s.folder, lib)):
                raise Err(line, f"there is no {lib} next to the program")
            s.libs[lib] = True
        s.emit('#pragma GCC diagnostic push')   # a declaration that does not fit the header must not build
        for w in ('int-conversion', 'incompatible-pointer-types', 'implicit-function-declaration'): s.emit(f'#pragma GCC diagnostic error "-W{w}"')
        s.emit(proto + " {")
        strings = [p for p, t in params if t == 'str']
        for p, t in params:
            if t in s.handles: s.emit(f'if (!o_{p}) ox_die("a NULL {t} was passed to C", {line});')
        for p in strings: s.emit(f"char *c_{p} = ox_cstr(o_{p}, {line});")   # C gets its own copy
        call = f"{name}({', '.join(('c_' if t == 'str' else 'o_') + p for p, t in params)})"
        if ret is None: s.emit(call + ';')
        elif ret == 'str': s.emit(f"const char *c = {call}; ox_str r = ox_from_c(c, {line});")   # copied before the arguments go
        else: s.emit(f"{s.ctype(ret, line)} r = {call};")
        for p in strings: s.emit(f"free(c_{p});")
        if ret is not None: s.emit("return r;")
        s.emit("}"); s.emit('#pragma GCC diagnostic pop')

    def prototype(s, n):
        params, ret, _, line = s.fns[n]
        ch = s.var_params[n]
        ps = ', '.join(f"{s.ctype(t, line)} *o_{p}" if i in ch else f"const {s.ctype(t, line)} *o_{p}" if s.byref(t, line) else f"{s.ctype(t, line)} o_{p}" for i, (p, t) in enumerate(params)) or 'void'
        return f"static {s.ctype(ret, line)} fn_{n.replace('.', '$')}({ps})"

    def call(s, e, want=None):
        _, line, name, args = e
        if isinstance(name, Method) and args:   # h.on_click(x) calls the function in the field
            field = name.rsplit('.', 1)[-1]
            t = s.receiver_type(args[0])
            ft = dict(s.structs[t][0]).get(field) if isinstance(t, str) and t in s.structs else None
            if isinstance(ft, Func):
                if name in s.fns: raise Err(line, f"'{field}' is both a function and a function field of {tname(t)}: rename one of them")
                c, _ = s.expr(('field', line, args[0], field))
                return s.call_value(s.temp(ft, c, line), ft, field, args[1:], line)
        if isinstance(name, Method) and args and name not in s.fns:   # x.f() where f is in the file that x's type is from
            found = s.imported_method(name, args[0])
            if found:
                name = found
                if s.par and name in s.serial:
                    why = s.serial[name]; why = why if why.startswith('a ') else why + '()'
                    raise Err(line, f"'{name}' calls {why}, which is not allowed inside a parallel loop")
        name = s.meant(name, args)
        found = s.local(name, line)
        if found and isinstance(found[0], Func): return s.call_value(found[2], found[0], name, args, line)
        if name in HELPERS and not s.own_fn(name) and name not in s.structs and name not in s.variants:
            if name == 'count' and len(args) == 2 and not s.is_test(args[1], line):
                text = args[0][0] not in ('array', 'repeat', 'map') and s.peek_type(args[0]) == 'str'
                name = 'count_str' if text else 'count_value'
            name = '$.' + name
        if isinstance(args, Args) or name in s.structs or name in s.templates: args = s.fill_fields(name, args, line)
        if name in s.generics and s.own_fn(name): name, args = s.instance(name, args, line)
        if name in s.templates: name, args = s.construct(name, args, line, want)
        if name == 'is_null' and not s.own_fn(name):
            if len(args) != 1: raise Err(line, "'is_null' takes 1 value, a C handle")
            v, t = s.expr(args[0])
            if t not in s.handles: raise Err(line, "'is_null' takes a value of an 'extern' type")
            return f"(!({v}))", 'bool'
        if name in s.structs:
            params = s.structs[name][0]
        elif s.own_fn(name): params = s.fns[name][0]
        elif name in s.variants:
            made = None
            if s.generic_variant(name): made, args = s.construct(name, args, line, want)
            enum, tag, types = s.variant(name, made)
            params = [(f"value {i + 1}", t) for i, t in enumerate(types)]
            if not params: raise Err(line, f"write '{name}' without ()")
        else: params = None
        if name in s.structs or name in s.variants: args = [s.move_last_use(a) for a in args]
        hints = [p[1] for p in params] if params else []
        if params is None and name in (*MATH, 'sqrt', 'floor', 'ceil', 'round') and s.builtin(name): hints = ['float'] * len(args)
        if name == 'unwrap_or' and s.builtin(name):   # the value of Some or Ok, else the fallback
            if len(args) != 2: raise Err(line, "'unwrap_or' takes an Option or a Result, and a fallback")
            c, t = s.expr(args[0])
            shape = s.enum_templates[t.base][1] if isinstance(t, App) and t.base in s.enum_templates else []
            if len(shape) != 2 or len(shape[0][1]) != 1 or len(shape[1][1]) > 1:
                raise Err(line, f"unwrap_or() needs a Result or an Option, not {tname(t)}")
            good = shape[0][0]; ok = s.variant(good, t)[2][0]
            if s.owns(t) or s.owns(ok): raise Err(line, f"unwrap_or() cannot copy a value that holds a list or map: use match")
            c = s.temp(t, c, line)
            d, dt = s.expr(args[1], 'float' if ok == 'float' else ok if s.builds(args[1]) else None)
            s.want(dt, ok, line, "the fallback of unwrap_or()")
            return s.temp(ok, f"{c}.tag == 0 ? {c}.u.v_{good.replace('.', '$')}.a0 : {d}", line), ok
        if name == 'len' and s.builtin(name) and len(args) == 1 and s.held_str(args[0]):
            c, _ = s.read_str(args[0], [])
            return s.temp('int', f"{c}.len", line), 'int'
        if name == 'copy' and s.builtin(name):
            if len(args) != 1: raise Err(line, "'copy' takes 1 value")
            c, ct = s.expr(args[0])
            if not s.owns(ct): raise Err(line, f"copy() needs a list, a map or a value holding one, not {tname(ct)}" + (": plain values are copied by '='" if ct else ""))
            s.ctype(ct, line); s.n += 1; r = f"t{s.n}"
            s.own(ct, r, "{0}", line)
            s.clone(ct, c, r, line)
            return r, ct
        if name in ('keys', 'values') and s.builtin(name):
            if len(args) != 1: raise Err(line, f"'{name}' takes 1 value")
            m, mt = s.expr(args[0])
            if not is_map(mt): raise Err(line, f"{name}() needs a map, not {tname(mt)}")
            if name == 'values' and is_set(mt): raise Err(line, "a set has no values: use keys()")
            item = mt.key if name == 'keys' else mt.val
            lt = ('list', item); cl, ci = s.ctype(lt, line), s.ctype(item, line); s.n += 1; r, i, v = f"t{s.n}", f"i{s.n}", f"v{s.n}"
            s.own(lt, r, "{0}", line)
            s.emit(f"for (int64_t {i} = 0; {i} < {m}.used; {i}++) {{ if ({m}.dead[{i}]) continue; {ci} {v};")
            s.clone(item, f"{m}.{'keys' if name == 'keys' else 'vals'}[{i}]", v, line)   # a value holding lists gets its own copy
            s.emit(f"ox_push_{cl}(&{r}, {v}); }}")
            return r, lt
        if name == 'clear' and len(args) == 1 and s.builtin(name):   # x.clear() is  x = []  or  x = {}
            t = s.place_type(args[0])
            if not is_list(t) and not is_map(t): raise Err(line, f"clear() needs a list, map or set, not {tname(t)}")
            s.statement(('assign', line, args[0], '', ('array', line, []) if is_list(t) else ('map', line, [])))
            return '', None
        if name == 'remove' and len(args) == 2 and s.builtin(name) and is_map(s.place_type(args[0])):
            raise Err(line, "remove() takes a position in a list: for a map or set use del(m, key)")
        if name == 'extend' and s.builtin(name):
            if len(args) != 2: raise Err(line, "'extend' takes 2 values")
            s.extend(args[0], args[1], line, "extend()")
            return '', None
        adds = name == 'push' or (name == 'insert' and s.builtin(name))
        if adds or name == 'pop' or (name == 'remove' and s.builtin(name)):
            n = {'push': 2, 'pop': 1, 'insert': 3, 'remove': 2}[name]
            if len(args) != n: raise Err(line, f"'{name}' takes {n} values")
            at = None
            if name in ('insert', 'remove'):
                at, it = s.value(args[1], args[2:]); s.want(it, 'int', line, f"{name}() position")
            if adds:
                args = [*args[:-1], s.move_last_use(args[-1])]
                new = s.literal_for(args[0], args[-1], element=True)
                hint = None
                if int_literal(args[-1]):
                    held = s.place_type(args[0])
                    if is_list(held): hint = held[1]
                elif s.builds(args[-1]):
                    held = s.place_type(args[0])
                    if is_list(held): hint = held[1]
                v, vt = new or s.expr(args[-1], hint)
                if s.owns(vt) and not new and not s.fresh(args[-1]): s.no_copy(vt, line)
            l, lt = s.lvalue(args[0])
            if not is_list(lt):
                array = isinstance(lt, tuple)   # [1, 2] is a fixed-size array unless the type says list
                raise Err(line, f"{name}() needs a list" + (f", but this is a fixed-size array: declare it as a list, like  var xs: [{tname(lt[1])}] = [...]" if array else ""))
            cl = s.ctype(lt, line)
            if not adds:
                out = f"ox_pop_{cl}(&{l}, {line})" if name == 'pop' else f"ox_remove_{cl}(&{l}, {at}, {line})"
                if not s.owns(lt[1]): return s.temp(lt[1], out, line, True), lt[1]
                s.n += 1; r = f"t{s.n}"
                s.own(lt[1], r, out, line)
                return r, lt[1]
            s.want(vt, lt[1], line, f"{name}()"); s.push_c(lt, l, v, line, at); return '', None
        if name == 'panic' and s.builtin(name):
            if len(args) != 1: raise Err(line, "'panic' takes a message, as in  panic(\"empty list\")")
            msg, mt = s.expr(args[0]); s.want(mt, 'str', line, "panic()")
            s.emit(f"ox_panic({msg}, {line});")
            return '', None
        if name == 'assert' and s.builtin(name):
            if len(args) not in (1, 2): raise Err(line, "'assert' takes a bool and an optional message")
            c, t = s.expr(args[0]); s.want(t, 'bool', line, "assert()")
            s.emit(f"if (!({c})) {{")   # the message is only worked out when the check fails
            msg = '(ox_str){"", 0, 0}'
            if len(args) == 2:
                msg, mt = s.expr(args[1]); s.want(mt, 'str', line, "assert() message")
            s.emit(f"ox_assert_fail({msg}, {line});"); s.emit("}")
            return '', None
        if s.par and s.own_fn(name) and name in s.serial:
            why = s.serial[name]; why = why if why.startswith('a ') else why + '()'
            raise Err(line, f"'{name}' calls {why}, which is not allowed inside a parallel loop")
        if name in ('set', 'get', 'has', 'del', 'add') and s.builtin(name): return s.map_call(name, line, args)
        if name == 'sort' and s.builtin('sort'):
            if len(args) != 1: raise Err(line, "'sort' takes 1 value")
            l, t = s.lvalue(args[0])
            if not isinstance(t, tuple) or t[1] not in ('int', 'float', 'str'):
                raise Err(line, f"sort() needs a list or array of int, float or str, not {tname(t)}")
            data, count = (f"{l}.data", f"{l}.len") if is_list(t) else (f"{l}.v", t[2])
            s.emit(f"ox_sort_{PRIM[t[1]]}({data}, {count});")
            return '', None
        if name == 'sort_by' and s.builtin(name): return s.sort_by(line, args)
        if name == 'reverse' and s.builtin(name):
            if len(args) != 1: raise Err(line, "'reverse' takes 1 value")
            if s.peek_type(args[0]) == 'str': raise Err(line, "reverse() needs a list or array, not str: join(reversed(chars(s)), \"\") reverses text")
            l, t = s.lvalue(args[0])
            if not isinstance(t, tuple): raise Err(line, f"reverse() needs a list or array, not {tname(t)}")
            data, count = (f"{l}.data", f"{l}.len") if is_list(t) else (f"{l}.v", t[2])
            s.n += 1; i, x = f"t{s.n}", f"r{s.n}"
            s.emit(f"for (int64_t {i} = 0; {i} < {count} / 2; {i}++) {{ {s.ctype(t[1], line)} {x} = {data}[{i}]; {data}[{i}] = {data}[{count} - 1 - {i}]; {data}[{count} - 1 - {i}] = {x}; }}")
            return '', None
        changes = s.var_params.get(name, set()) if s.own_fn(name) else set()
        vals = []
        for i, a in enumerate(args):
            if i in changes:
                root = a
                while root[0] in ('field', 'index'): root = root[2]
                if root[0] != 'var': raise Err(line, f"'{name}' changes this value, so pass a variable")
                if any(j != i and mentions(b, root[2]) for j, b in enumerate(args)):
                    raise Err(line, f"'{root[2]}' is changed by '{name}', so it cannot also appear in another argument")
                vals.append(s.lvalue(a))
            elif s.own_fn(name) and i < len(hints) and isinstance(hints[i], Func):
                vals.append(s.func_value(a, hints[i], line))
            elif name in s.structs and i < len(hints) and isinstance(hints[i], Func):
                vals.append(s.stored_function(a, hints[i], line))
            elif (name in s.structs or name in s.variants) and i < len(hints) and s.owns(hints[i]):
                if is_map(hints[i]) and a[0] == 'map':
                    s.n += 1; r = f"t{s.n}"
                    s.own(hints[i], r, "{0}", line); s.fill_map(hints[i], r, a)
                    vals.append((r, hints[i]))
                elif is_list(hints[i]) and a[0] in ('array', 'repeat'): vals.append((s.new_list(hints[i], a, line), hints[i]))
                else:
                    c, t = s.expr(a, hints[i] if s.builds(a) else None)
                    if not s.fresh(a) and s.owns(t): s.no_copy(t, line)
                    vals.append((c, t))
            elif s.own_fn(name) and i < len(hints) and is_list(hints[i]) and a[0] in ('array', 'repeat'):
                vals.append((s.new_list(hints[i], a, line), hints[i]))
            elif i == 1 and name in ('find', 'contains') and s.builtin(name) and isinstance(vals[0][1], tuple) and not is_map(vals[0][1]):
                elem = vals[0][1][1]   # the value looked for is written as an item: [3] in a list of lists, None, 1 among floats
                if is_list(elem) and a[0] in ('array', 'repeat'): vals.append((s.new_list(elem, a, line), elem))
                else: vals.append(s.value(a, args[i+1:], elem if s.builds(a) else None))
            else: vals.append(s.value(a, args[i+1:], hints[i] if i < len(hints) else None))
        for a in e[3]:   # a captured value must not change while the call holds its copy
            if a[0] == 'var' and 'lambda$' in a[2]:
                for v in s.captured(a[2]):
                    direct = any(root_name(b) == v for i, b in enumerate(e[3]) if i in s.var_params.get(name, ()))
                    if direct or s.changed_by(e[3], v): raise Err(line, f"'{v}' is used by the anonymous function, so this call cannot also change it")
        if params is None and name in ('min', 'max', 'pow') and s.builtin(name) and any(t == 'float' for _, t in vals):
            vals = [s.expr(a, 'float') if int_literal(a) else v for a, v in zip(args, vals)]
        if params is not None:
            if len(vals) != len(params): raise Err(line, f"'{name}' takes {nvalues(len(params))}, got {len(vals)}")
            if s.own_fn(name):   # a fixed array where a list is only read: a view of the same items, nothing is copied
                vals = [s.view(c, t, line) if i not in changes and is_list(pt) and isinstance(t, tuple) and t[0] == 'arr' and t[1] == pt[1]
                        else (c, t) for i, ((c, t), (_, pt)) in enumerate(zip(vals, params))]
            for (c, t), (pn, pt) in zip(vals, params): s.want(t, pt, line, "count()" if name.startswith('$.count_') else f"'{pn}' of '{name}'")
            cs = ', '.join('&' + c if s.own_fn(name) and (i in changes or s.byref(t, line)) else c for i, (c, t) in enumerate(vals))
            if name in s.structs and s.owns(name):
                s.n += 1; r = f"t{s.n}"
                s.own(name, r, "{0}", line)
                for (c, t), (f, ft) in zip(vals, params):
                    s.emit(f"{r}.f_{f} = {s.take(ft, c, line) if s.owns(ft) else c};")
                    if s.counted(ft): s.retain(ft, f"{r}.f_{f}", line)
                return r, name
            if name in s.variants and s.owns(enum):
                s.n += 1; r = f"t{s.n}"
                s.own(enum, r, f"{{ .tag = {tag} }}", line)
                for i, ((c, t), (_, pt)) in enumerate(zip(vals, params)):
                    slot = f"{r}.u.v_{name.replace('.', '$')}.a{i}"
                    s.emit(f"{slot} = {s.take(pt, c, line) if s.owns(pt) else c};")
                    if s.counted(pt): s.retain(pt, slot, line)
                return r, enum
            if name in s.variants:
                return s.temp(enum, f"{{ .tag = {tag}, .u.v_{name.replace('.', '$')} = {{ {cs} }} }}", line), enum
            if name in s.structs:
                return s.temp(name, "{" + cs + "}", line), name
            ret = s.fns[name][1]
            if ret is None: s.emit(f"fn_{name.replace('.', '$')}({cs});"); return '', None
            if s.owns(ret):
                s.n += 1; r = f"t{s.n}"
                s.own(ret, r, f"fn_{name.replace('.', '$')}({cs})", line)
                return r, ret
            return s.temp(ret, f"fn_{name.replace('.', '$')}({cs})", line, True), ret
        if name in ('write', 'key', 'sleep', 'random', 'clear', 'home'):
            if s.par: raise Err(line, f"{name}() is not allowed inside a parallel loop")
            count = 0 if name in ('key', 'clear', 'home') else 1
            if name != 'write' and len(vals) != count: raise Err(line, f"'{name}' takes {count} values")
            if name in ('sleep', 'random'): s.want(vals[0][1], 'int', line, f"{name}()")
            if name == 'key': return s.temp('int', "ox_key()", line), 'int'
            if name == 'random': return s.temp('int', f"ox_random({vals[0][0]}, {line})", line), 'int'
            if name == 'sleep': s.emit(f"ox_sleep({vals[0][0]});")
            if name == 'clear': s.emit('ox_term(); fputs("\\033[2J\\033[H", stdout);')
            if name == 'home': s.emit('fputs("\\033[H", stdout);')
            if name == 'write':
                for c, t in vals: s.show(t, c, 'stdout', line, 'write')
            return '', None
        if name == 'args':
            if vals: raise Err(line, "'args' takes 0 values")
            t = ('list', 'str'); cl = s.ctype(t, line)
            s.n += 1; r = f"t{s.n}"
            s.own(t, r, "{0}", line)
            # the strings point at the program's own arguments, so there is nothing to count or free
            s.emit(f"for (int i = 1; i < ox_argc; i++) ox_push_{cl}(&{r}, (ox_str){{ox_argv[i], (int64_t)strlen(ox_argv[i]), 0}});")
            return r, t
        if name == 'split':
            if len(vals) != 2: raise Err(line, "'split' takes 2 values")
            (c, ct), (d, dt) = vals
            s.want(ct, 'str', line, "split()"); s.want(dt, 'str', line, "split()")
            t = ('list', 'str'); cl = s.ctype(t, line)
            s.n += 1; r = f"t{s.n}"
            s.own(t, r, "{0}", line)
            # every part points into the original string and holds its own reference to it
            s.emit(f"{{ ox_str a = {c}, sep = {d}; if (!sep.len) ox_die(\"split() needs a separator\", {line});")
            s.emit("for (int64_t i = 0, from = 0;;) { bool hit = sep.len <= a.len - i && !memcmp(a.p + i, sep.p, (size_t)sep.len);")
            s.emit("if (!hit && i < a.len) { i++; continue; }")
            s.emit(f"ox_str part = {{a.p + from, i - from, a.rc}}; ox_retain_ox_str(&part); ox_push_{cl}(&{r}, part);")
            s.emit("if (!hit) break; i += sep.len; from = i; } }")
            return r, t
        if name in ('input', 'eof', 'read_file'):
            if s.par and name != 'read_file': raise Err(line, f"{name}() is not allowed inside a parallel loop")
            if name == 'input':
                if len(vals) > 1: raise Err(line, "'input' takes at most a prompt, as in  input(\"name: \")")
                if vals:
                    s.want(vals[0][1], 'str', line, "input() prompt")
                    s.emit(f"ox_print({vals[0][0]});")
                return s.temp('str', f"ox_input({line})", line, True), 'str'
            count = 1 if name == 'read_file' else 0
            if len(vals) != count: raise Err(line, f"'{name}' takes {count} value{'s' if count != 1 else ''}")
            if name == 'eof': return s.temp('bool', "ox_eof()", line), 'bool'
            s.want(vals[0][1], 'str', line, "read_file()")
            return s.temp('str', f"ox_read_file({vals[0][0]}, {line})", line, True), 'str'
        if name in UI:
            if s.par: raise Err(line, f"{name}() is not allowed inside a parallel loop")
            sig = UI[name]
            if len(vals) != len(sig): raise Err(line, f"'{name}' takes {nvalues(len(sig))}, got {len(vals)}")
            for (c, t), want in zip(vals, sig):
                if want: s.want(t, want, line, f"{name}()")
            s.ui = True
            a = [c for c, _ in vals]
            if name == 'running': return s.temp('bool', 'ox_running()', line), 'bool'
            if name in ('mouse_x', 'mouse_y'): return s.temp('int', f'ox_{name}()', line), 'int'
            if name == 'key_text': return s.temp('str', 'ox_key_text()', line, True), 'str'
            if name == 'text':
                t = vals[2][1]
                if t not in ('str', 'int'): raise Err(line, "text() shows a str or an int")
                s.emit(f"ox_text_{t}({', '.join(a)});")
            else: s.emit(f"ox_{name}({', '.join(a)});")
            return '', None
        if name == 'print':
            if s.par: raise Err(line, "print is not allowed inside a parallel loop")
            for i, (c, t) in enumerate(vals):
                if i: s.emit('putchar(\' \');')
                s.show(t, c, 'stdout', line)
            s.emit("putchar('\\n');"); return '', None
        if (name == 'sum' or (name in ('min', 'max') and len(vals) == 1)) and s.builtin(name):
            if len(vals) != 1: raise Err(line, "'sum' takes 1 value")
            c, t = vals[0]
            if not isinstance(t, tuple) or is_map(t) or t[1] not in (('int', 'float') if name == 'sum' else ('int', 'float', 'str')):
                raise Err(line, f"{name}() needs a list or array of int{' or float' if name == 'sum' else ', float or str'}, not {tname(t)}")
            elem = t[1]
            data, count = (f"{c}.data", f"{c}.len") if is_list(t) else (f"{c}.v", t[2])
            s.n += 1; i = f"t{s.n}"
            x = f"{data}[{i}]"
            if elem == 'str':   # find where it is first, so the str is taken once
                s.emit(f'if ({count} == 0) ox_die("{name}() of an empty list", {line});')
                best = s.temp('int', '0', line)
                s.emit(f"for (int64_t {i} = 1; {i} < {count}; {i}++) if (ox_str_cmp({x}, {data}[{best}]) {'<' if name == 'min' else '>'} 0) {best} = {i};")
                return s.temp('str', f"{data}[{best}]", line), 'str'
            if name == 'sum':
                r = s.temp(elem, '0', line)
                step = f"{r} += {x};" if elem == 'float' else f"{r} = ox_add({r}, {x}, {line});"
                start = 0
            else:
                s.emit(f'if ({count} == 0) ox_die("{name}() of an empty list", {line});')
                r = s.temp(elem, f"{data}[0]", line)
                step = f"{r} = f{name}({r}, {x});" if elem == 'float' else f"if ({x} {'<' if name == 'min' else '>'} {r}) {r} = {x};"
                start = 1
            s.emit(f"for (int64_t {i} = {start}; {i} < {count}; {i}++) {{ {step} }}")
            return r, elem
        if name in ('abs', 'min', 'max') and s.builtin(name):
            count = 1 if name == 'abs' else 2
            if len(vals) != count: raise Err(line, f"'{name}' takes {count} value{'s' if count > 1 else ''}")
            c, t = vals[0]
            if t not in (('int', 'float') if name == 'abs' else ('int', 'float', 'str')): raise Err(line, f"{name}() needs int{' or float' if name == 'abs' else ', float or str'}, not {tname(t)}")
            if name == 'abs':
                return s.temp(t, f"fabs({c})" if t == 'float' else f"{c} < 0 ? ox_sub(0, {c}, {line}) : {c}", line), t
            d, dt = vals[1]
            if dt != t: raise Err(line, f"'{name}' needs matching types, got {tname(t)} and {tname(dt)}")
            if t == 'float': return s.temp(t, f"f{name}({c}, {d})", line), t
            if t == 'str': return s.temp(t, f"ox_str_cmp({c}, {d}) {'<' if name == 'min' else '>'} 0 ? {c} : {d}", line), t
            return s.temp(t, f"{c} {'<' if name == 'min' else '>'} {d} ? {c} : {d}", line), t
        if name == 'contains' and s.builtin(name):
            if len(vals) != 2: raise Err(line, "'contains' takes 2 values")
            (c, ct), (d, dt) = vals
            if ct != 'str' and not isinstance(ct, tuple):
                raise Err(line, f"contains() needs a str, a list or an array, not {tname(ct)}" + (": use has(m, key)" if is_map(ct) else ""))
            return s.search(c, ct, d, dt, args[1], line, "contains()")
        if name == 'find' and s.builtin(name):
            if len(vals) != 2: raise Err(line, "'find' takes 2 values")
            (c, ct), (d, dt) = vals
            if isinstance(ct, tuple) and not is_map(ct): return s.search(c, ct, d, dt, args[1], line, "find()", True)
            if ct != 'str': raise Err(line, f"find() needs a str, a list or an array, not {tname(ct)}")
            s.want(dt, 'str', line, "find()")
            return s.temp('int', f"ox_find({c}, {d})", line), 'int'
        if name == 'join' and s.builtin(name):
            if len(vals) != 2: raise Err(line, "'join' takes 2 values")
            (c, ct), (d, dt) = vals
            if ct == 'str' and isinstance(dt, tuple) and not is_map(dt): (c, ct), (d, dt) = (d, dt), (c, ct)   # ", ".join(words)
            if not isinstance(ct, tuple) or ct[1] != 'str': raise Err(line, f"join() needs a list or array of str, not {tname(ct)}")
            s.want(dt, 'str', line, "join()")
            data, count = (f"{c}.data", f"{c}.len") if is_list(ct) else (f"{c}.v", ct[2])
            return s.temp('str', f"ox_join({data}, {count}, {d}, {line})", line, True), 'str'
        if name == 'replace' and s.builtin(name):
            if len(vals) != 3: raise Err(line, "'replace' takes 3 values")
            for c, t in vals: s.want(t, 'str', line, "replace()")
            return s.temp('str', f"ox_replace({', '.join(c for c, _ in vals)}, {line})", line, True), 'str'
        if name in ('floor', 'ceil', 'round', 'trim') and s.builtin(name):
            if len(vals) != 1: raise Err(line, f"'{name}' takes 1 value")
            c, t = vals[0]
            if name == 'trim':
                s.want(t, 'str', line, "trim()")
                return s.temp('str', f"ox_trim({c})", line), 'str'
            s.want(t, 'float', line, f"{name}()")
            return s.temp('float', f"{name}({c})", line), 'float'
        if name in ('list_dir', 'is_file', 'is_dir') and s.builtin(name):
            if len(vals) != 1 or vals[0][1] != 'str': raise Err(line, f"'{name}' takes 1 str, a path")
            s.fs = True
            if name != 'list_dir': return s.temp('bool', f"ox_{name}({vals[0][0]}, {line})", line), 'bool'
            t = ('list', 'str'); cl = s.ctype(t, line)
            s.n += 1; r = f"t{s.n}"
            s.own(t, r, "{0}", line)
            s.emit(f"{{ int64_t count; char **names = ox_names({vals[0][0]}, &count, {line});")
            s.emit(f"for (int64_t i = 0; i < count; i++) {{ ox_push_{cl}(&{r}, ox_heap(names[i], (int64_t)strlen(names[i]))); free(names[i]); }} free(names); }}")
            return r, t
        if name == 'read_part' and s.builtin(name):
            if [t for _, t in vals] != ['str', 'int', 'int']: raise Err(line, "'read_part' takes a path (str), a start (int) and a count (int)")
            return s.temp('str', f"ox_read_part({vals[0][0]}, {vals[1][0]}, {vals[2][0]}, {line})", line, True), 'str'
        if name in ('append_file', 'make_dir', 'remove_file', 'rename_file') and s.builtin(name):
            if s.par: raise Err(line, f"{name}() is not allowed inside a parallel loop")
            count = 1 if name in ('make_dir', 'remove_file') else 2
            if len(vals) != count or any(t != 'str' for _, t in vals): raise Err(line, f"'{name}' takes {count} str value{'s' if count > 1 else ''}")
            s.fs = True
            call = f"ox_{name}({', '.join(c for c, _ in vals)}, {line})"
            if name != 'append_file': return s.temp('bool', call, line), 'bool'
            s.emit(call + ';')
            return '', None
        if name == 'run' and s.builtin(name):
            if s.par: raise Err(line, "run() is not allowed inside a parallel loop")
            at = vals[0][1] if len(vals) == 1 else None
            if not (isinstance(at, tuple) and at[1] == 'str'): raise Err(line, "'run' takes a list of str: the program, then its arguments, as in  run([\"git\", \"status\"])")
            s.proc = True
            t = Several(['int', 'str']); s.structs[t] = ([('0', 'int'), ('1', 'str')], line)
            cl = s.ctype(t, line); a = vals[0][0]
            data, count = (f"{a}.data", f"{a}.len") if is_list(at) else (f"{a}.v", at[2])
            s.n += 1; r = f"r{s.n}"
            s.emit(f"{cl} {r} = {{0}}; {r}.f_0 = ox_run({data}, {count}, &{r}.f_1, {line});")
            return s.temp(t, r, line, True), t
        if name == 'env' and s.builtin(name):
            if len(vals) != 1 or vals[0][1] != 'str': raise Err(line, "'env' takes 1 str, the name of an environment variable")
            return s.temp('str', f"ox_env({vals[0][0]})", line), 'str'
        if name == 'time_ms' and s.builtin(name):
            if vals: raise Err(line, "'time_ms' takes 0 values")
            return s.temp('int', "ox_time_ms()", line), 'int'
        if name == 'unix_time' and s.builtin(name):
            if vals: raise Err(line, "'unix_time' takes 0 values")
            return s.temp('int', "(int64_t)time(0)", line), 'int'
        if name == 'format_time' and s.builtin(name):
            if len(vals) != 2 or vals[0][1] != 'int' or vals[1][1] != 'str':
                raise Err(line, "'format_time' takes a time and a pattern, as in  format_time(unix_time(), \"%Y-%m-%d\")")
            return s.temp('str', f"ox_format_time({vals[0][0]}, {vals[1][0]}, {line})", line, True), 'str'
        if name in MATH and s.builtin(name):
            count = MATH[name]
            if len(vals) != count: raise Err(line, f"'{name}' takes {count} value{'s' if count > 1 else ''}")
            for c, t in vals: s.want(t, 'float', line, f"{name}()")
            return s.temp('float', f"{name}({', '.join(c for c, _ in vals)})", line), 'float'
        if name == 'pow' and s.builtin(name):
            if len(vals) != 2: raise Err(line, "'pow' takes 2 values")
            (c, t), (d, dt) = vals
            if t not in ('int', 'float'): raise Err(line, f"pow() needs int or float, not {tname(t)}")
            if dt != t: raise Err(line, f"'pow' needs matching types, got {tname(t)} and {tname(dt)}")
            return s.temp(t, f"ox_pow({c}, {d}, {line})" if t == 'int' else f"pow({c}, {d})", line), t
        if name == 'write_file' and s.builtin(name):
            if s.par: raise Err(line, "write_file() is not allowed inside a parallel loop")
            if len(vals) != 2: raise Err(line, "'write_file' takes 2 values")
            (c, ct), (d, dt) = vals
            s.want(ct, 'str', line, "write_file()"); s.want(dt, 'str', line, "write_file()")
            s.emit(f"ox_write_file({c}, {d}, {line});")
            return '', None
        if name in ('exit', 'eprint') and s.builtin(name):
            if s.par: raise Err(line, f"{name}() is not allowed inside a parallel loop")
            if name == 'exit':
                if len(vals) != 1: raise Err(line, "'exit' takes 1 value")
                c, t = vals[0]; s.want(t, 'int', line, "exit()")
                s.emit(f"ox_exit({c}, {line});")
                return '', None
            s.emit('fflush(stdout);')   # keeps the two streams in order
            for i, (c, t) in enumerate(vals):
                if i: s.emit("fputc(' ', stderr);")
                s.show(t, c, 'stderr', line)
            s.emit("fputc('\\n', stderr);")
            return '', None
        if name in ('starts_with', 'ends_with') and s.builtin(name):
            if len(vals) != 2: raise Err(line, f"'{name}' takes 2 values")
            (c, ct), (d, dt) = vals
            s.want(ct, 'str', line, f"{name}()"); s.want(dt, 'str', line, f"{name}()")
            return s.temp('bool', f"ox_{name}({c}, {d})", line), 'bool'
        if name == 'chr' and s.builtin('chr'):
            if len(vals) != 1: raise Err(line, "'chr' takes 1 value")
            c, t = vals[0]; s.want(t, 'int', line, "chr()")
            return s.temp('str', f"ox_chr({c}, {line})", line, True), 'str'
        if name == 'try_write_file' and s.builtin(name):
            if s.par: raise Err(line, "try_write_file() is not allowed inside a parallel loop")
            if len(vals) != 2: raise Err(line, "'try_write_file' takes 2 values")
            (c, ct), (d, dt) = vals
            s.want(ct, 'str', line, "try_write_file()"); s.want(dt, 'str', line, "try_write_file()")
            return s.temp('FileWrite', f"ox_try_write_file({c}, {d}, {line})", line, True), 'FileWrite'
        if name == 'try_read_file' and s.builtin(name):
            if len(vals) != 1: raise Err(line, "'try_read_file' takes 1 value")
            c, t = vals[0]; s.want(t, 'str', line, "try_read_file()")
            return s.temp('FileRead', f"ox_try_read_file({c}, {line})", line, True), 'FileRead'
        if name in ('lower', 'upper') and s.builtin(name):
            if len(vals) != 1: raise Err(line, f"'{name}' takes 1 value")
            c, t = vals[0]; s.want(t, 'str', line, f"{name}()")
            first = 'A' if name == 'lower' else 'a'
            return s.temp('str', f"ox_case({c}, '{first}', {line})", line, True), 'str'
        if name == 'last': raise Err(line, "unknown function 'last': write xs[len(xs) - 1]")
        t = s.receiver_type(args[0]) if args else None
        if isinstance(t, str) and t in s.structs and any(f == name and isinstance(ft, Func) for f, ft in s.structs[t][0]):
            raise Err(line, f"'{name}' is a function field: call it as  x.{name}(...)")
        if isinstance(name, Method) and any(f == name and isinstance(ft, Func) for fields, _ in s.structs.values() for f, ft in fields):
            raise Err(line, f"'{name}' is a function field: put the struct in a variable first, then call  x.{name}(...)")
        if name == 'first': raise Err(line, "unknown function 'first': write xs[0]")
        if name not in BUILTINS and name in CALL_HINTS: raise Err(line, f"unknown function '{name}': use '{CALL_HINTS[name]}'")
        if name == 'range': raise Err(line, "there is no range(): write for i in 0..n")
        if name not in BUILTINS and name in CALL_ADVICE: raise Err(line, f"unknown function '{name}': {CALL_ADVICE[name]}")
        if name not in BUILTINS: raise Err(line, f"unknown function '{name}'" + did_you_mean(name, [*(n for n in s.fns if '$' not in n), *s.structs, *s.variants, *sorted(BUILTINS | MORE_BUILTINS | set(HELPERS))]))
        if len(vals) != 1: raise Err(line, f"'{name}' takes 1 value")
        c, t = vals[0]
        if name == 'len':
            if t == 'str' or is_map(t): return s.temp('int', f"{c}.len", line), 'int'
            if not isinstance(t, tuple): raise Err(line, "len() needs a string, array or list")
            if is_list(t): return s.temp('int', f"{c}.len", line), 'int'
            return f"INT64_C({t[2]})", 'int'
        if name == 'str':
            if t == 'str': return s.temp('str', c, line), 'str'
            if t == 'bool': return s.temp('str', f'{c} ? (ox_str){{"true", 4, 0}} : (ox_str){{"false", 5, 0}}', line), 'str'
            if t not in ('int', 'float'):   # the same text print() shows
                s.n += 1; b = f"b{s.n}"
                s.emit(f"ox_sb {b} = {{0, 0, 0}};")
                s.show(t, c, f"(&{b})", line, 'convert', False, True)
                return s.temp('str', f"ox_sb_str(&{b})", line, True), 'str'
            return s.temp('str', f"ox_str_{t}({c})", line, True), 'str'
        if name == 'is_int': s.want(t, 'str', line, "is_int()"); return s.temp('bool', f"ox_is_int({c})", line), 'bool'
        if name == 'is_float': s.want(t, 'str', line, "is_float()"); return s.temp('bool', f"ox_is_float({c})", line), 'bool'
        if name == 'float' and t == 'str': return s.temp('float', f"ox_parse_float({c}, {line})", line), 'float'
        if name == 'float': s.want(t, 'int', line, "float()"); return s.temp('float', f"(double){c}", line), 'float'
        if name == 'int' and t == 'str': return s.temp('int', f"ox_parse_int({c}, {line})", line), 'int'
        s.want(t, 'float', line, f"{name}()")
        if name == 'int': return s.temp('int', f"ox_int({c}, {line})", line), 'int'
        return s.temp('float', f"sqrt({c})", line), 'float'

    def extend(s, target, source, line, what):
        """extend(xs, ys), xs += ys: adds a separate copy of every item of ys to the end of xs."""
        new = s.literal_for(target, source)
        c, t = new or s.expr(source)
        l, lt = s.lvalue(target)
        if not is_list(lt): raise Err(line, f"{what} needs a list, not {tname(lt)}")
        if not (isinstance(t, tuple) and t[1] == lt[1]):
            raise Err(line, f"{what} needs a list or array of {tname(lt[1])}, not {tname(t)}" + (": to add one item use push() or += [item]" if t == lt[1] else ""))
        if root_name(target) == root_name(source) and is_list(t):   # xs += xs: growing xs moves its items
            s.n += 1; r = f"t{s.n}"
            s.own(t, r, "{0}", line); s.clone(t, c, r, line); c = r
        s.append_copies(lt, l, c, t, line)

    def append_copies(s, lt, l, c, t, line):
        """Pushes onto the list l (of type lt) a copy of each item of the list or array c (of type t)."""
        data, count = (f"{c}.data", f"{c}.len") if is_list(t) else (f"{c}.v", t[2])
        s.n += 1; i, x = f"i{s.n}", f"x{s.n}"
        s.emit(f"for (int64_t {i} = 0; {i} < {count}; {i}++) {{ {s.ctype(lt[1], line)} {x} = {{0}};")
        s.clone(lt[1], f"{data}[{i}]", x, line)   # push() takes over what the copy holds
        s.emit(f"ox_push_{s.ctype(lt, line)}(&{l}, {x}); }}")

    def map_call(s, name, line, args):
        n = 2 if name in ('has', 'del', 'add') else 3
        if len(args) != n: raise Err(line, f"'{name}' takes {n} values")
        if name in ('set', 'del', 'add'): m, mt = s.lvalue(args[0])
        else: m, mt = s.value(args[0], args[1:])
        if name == 'add' and not is_set(mt): raise Err(line, f"add() needs a set, not {tname(mt)}" + (": use push()" if is_list(mt) else ""))
        if not is_map(mt): raise Err(line, f"{name}() needs a map, not {tname(mt)}")
        if name in ('get', 'set') and is_set(mt): raise Err(line, f"a set has no values: use add(), has() and del(), not {name}()")
        cl = s.ctype(mt, line)
        # the map was found first: if it sits in a list that the key or value then grows, it would move
        if name in ('set', 'del', 'add') and indexed(args[0]) and s.changed_by(args[1:], root_name(args[0])):
            raise Err(line, f"'{root_name(args[0])}' is changed while its map is being updated: put the value in a variable first")
        key, kt = s.value(args[1], args[2:]); s.want(kt, mt.key, line, f"key of {name}()")
        if name == 'del': s.emit(f"ox_del_{cl}(&{m}, {key});"); return '', None
        if name == 'add': s.emit(f"ox_set_{cl}(&{m}, {key}, true, {line});"); return '', None
        if name == 'has': return s.temp('bool', f"ox_find_{cl}(&{m}, {key}) >= 0", line), 'bool'
        if name == 'get' and s.owns(mt.val): raise Err(line, "get() would copy this value; use m[key] to work on it in place, after has(m, key)")
        if name == 'set':
            if not s.update_in_place(mt, m, key, args, line): s.map_set(mt, m, key, args[2], line)
            return '', None
        v, vt = s.value(args[2], [], mt.val)
        s.want(vt, mt.val, line, f"value of {name}()")
        s.n += 1; at = f"t{s.n}"
        s.emit(f"int64_t {at} = ox_find_{cl}(&{m}, {key});")
        return s.temp(mt.val, f"{at} >= 0 ? {m}.vals[{at}] : {v}", line), mt.val

    def update_in_place(s, mt, m, key, args, line):
        """set(m, k, get(m, k, d) + x), also written m[k] = m.get(k, d) + x, looks the key up once.
        Only for names and literals, which cannot change the map while the new value is worked out."""
        e = args[2]
        if mt.val not in ('int', 'float') or e[0] != 'bin' or e[3][0] != 'call' or e[3][2] != 'get' or not s.builtin('get'): return False
        get, x = e[3][3], e[4]
        same = lambda a, b: a[0] == b[0] and a[2:] == b[2:]
        if len(get) != 3 or not (same(get[0], args[0]) and same(get[1], args[1]) and all(plain(a) for a in (args[1], get[2], x))): return False
        d, dt = s.value(get[2], [], mt.val); s.want(dt, mt.val, line, 'value of get()')
        cl = s.ctype(mt, line)
        at = s.temp('int', f"ox_find_{cl}(&{m}, {key})", line)
        old = s.temp(mt.val, f"{at} >= 0 ? {m}.vals[{at}] : {d}", line)
        s.scopes[-1]['%old'] = (mt.val, False, old)
        v, vt = s.expr(('bin', line, e[2], ('var', line, '%old'), x)); del s.scopes[-1]['%old']
        s.want(vt, mt.val, line, 'value of set()')
        s.emit(f"if ({at} >= 0) {m}.vals[{at}] = {v}; else ox_set_{cl}(&{m}, {key}, {v}, {line});")
        return True

    def map_set(s, mt, m, key, e, line, what='value of set()'):
        cl = s.ctype(mt, line)
        new = is_list(mt.val) and e[0] in ('array', 'repeat')
        v, vt = (s.new_list(mt.val, e, line), mt.val) if new else s.value(e, [], mt.val)
        s.want(vt, mt.val, line, what)
        if s.owns(vt) and not new and not s.fresh(e): s.no_copy(vt, line)
        s.emit(f"ox_set_{cl}(&{m}, {key}, {v}, {line});")
        if s.owns(vt): s.emit(f"{v} = ({s.ctype(vt, line)}){{0}};")   # moved into the map

    def fill_map(s, mt, m, e):
        """Adds the pairs of a {k: v, ...} literal to the new, empty map m, in written order."""
        seen = set()
        for k, v in e[2]:
            line = k[1]
            p = Parser([]); p.consts = s.consts
            try: const = p.fold(k)
            except Err: const = None
            if const is not None:
                if const in seen: raise Err(line, "this value is already in the set literal" if is_set(mt) else "this key is already in the map literal")
                seen.add(const)
            if (v is None) != is_set(mt):
                raise Err(line, f"a set is written {{a, b}}, without ':'" if is_set(mt) else "a map needs a value for each key, as in  {\"a\": 1}")
        pairs = [(k, v if v is not None else ('bool', k[1], 'true')) for k, v in e[2]]
        if len(pairs) >= 16:   # constant pairs are added by one loop over two tables, which compiles much sooner
            keys = [s.initializer(k, mt.key) for k, _ in pairs]
            vals = [s.initializer(v, mt.val) for _, v in pairs]
            if None not in keys and None not in vals:
                line = e[1]
                s.n += 1; ks, vs, i = f"k{s.n}", f"v{s.n}", f"i{s.n}"
                s.emit(f"static const {s.ctype(mt.key, line)} {ks}[] = {{{', '.join(keys)}}};")
                s.emit(f"static const {s.ctype(mt.val, line)} {vs}[] = {{{', '.join(vals)}}};")
                s.emit(f"for (int64_t {i} = 0; {i} < {len(pairs)}; {i}++) {{")
                s.map_set(mt, m, f"{ks}[{i}]", ('done', line, f"{vs}[{i}]", mt.val), line, 'value in the map')
                s.emit("}")
                return
        for k, v in pairs:
            line = k[1]
            key, kt = s.value(k, [v]); s.want(kt, mt.key, line, 'key in the map')
            s.map_set(mt, m, key, v, line, 'value in the map')

    def is_test(s, e, line):
        """Whether count()'s second value is a function that tests items, not something to look for."""
        if s.reads_field(e): return isinstance(s.type_of(e), Func)
        if e[0] != 'var': return False
        local = s.local(e[2], line)
        return e[2] in s.fns or bool(local) and isinstance(local[0], Func)

    def peek_type(s, e):
        """The type a map literal's first key or value has, without keeping any code for it."""
        if e[0] in ('array', 'repeat', 'map'): raise Err(e[1], "write the map's type for this value, like  var m: {str: [int]} = {...}")
        mark, n = len(s.out), s.n
        t = s.expr(e)[1]
        del s.out[mark:]; s.n = n
        if t is None: raise Err(e[1], "nothing to store: that function returns no value")
        return t

    def lvalue(s, e, inside=False):
        """inside: only something within one of e's entries changes, not which entries it has."""
        k, line = e[0], e[1]
        if k == 'var':
            t, mut, c = s.lookup(e[2], line)
            if s.par and any(e[2] in sc for sc in s.scopes[:s.par[0]]):
                raise Err(line, f"parallel loop cannot change outer variable '{e[2]}' (only 'sum' variables, with +=)")
            lock = s.reading.get(e[2])
            if lock == 'keys' and not inside: raise Err(line, f"'{e[2]}' cannot change while 'for' is reading " + ("it" if is_set(t) else f"its keys; only a value can, as in {e[2]}[key]"))
            if lock and lock != 'keys': raise Err(line, f"'{e[2]}' cannot change while '{lock}' is reading it")
            holder = next((n for n, root in s.borrows.items() if root == e[2]), None)
            if holder: raise Err(line, f"'{e[2]}' cannot change while '{holder}' still names a part of it: use '{holder}' before this line, or take a copy()")
            if not mut and e[2] in s.parts: raise Err(line, f"'{e[2]}' only reads a part of '{s.parts[e[2]]}': change '{s.parts[e[2]]}' itself, or work on a copy()")
            if not mut and '.' in e[2]: raise Err(line, f"'{e[2]}' is a constant and cannot change")
            if not mut and e[2] in s.caps: raise Err(line, f"'{e[2]}' is read-only inside an anonymous function: return a value instead")
            if not mut and e[2] in s.items: raise Err(line, f"'{e[2]}' cannot change: a 'for' item is read-only; write  for var {e[2]} in {s.items[e[2]]}  to change the items")
            if not mut: raise Err(line, f"'{e[2]}' cannot change (declare it with 'var')")
            return c, t
        if k == 'field':
            a, ta = s.lvalue(e[2], inside); return f"{a}.f_{e[3]}", s.field(ta, e[3], line)
        if k == 'index':
            # m[k] changes an entry in place, which a loop over the keys of m allows
            a, ta = s.lvalue(e[2], is_map(s.type_of(e[2])))
            if is_set(ta): raise Err(line, SET_INDEX)
            if ta == 'str': raise Err(line, "a string cannot be changed")
            if is_map(ta):
                s.check_index(e)
                at = s.map_at(a, ta, e, line)
                return f"{a}.vals[{at}]", ta.val
            if not isinstance(ta, tuple): raise Err(line, f"cannot index {tname(ta)}")
            s.check_index(e); s.not_negative(e[3], line)
            i, ti = s.expr(e[3]); s.want(ti, 'int', line, "index")
            if is_list(ta):
                j = s.temp('int', f"ox_idx({i}, {a}.len, {line})", line)
                return f"{a}.data[{j}]", ta[1]
            j = s.temp('int', f"ox_idx({i}, {ta[2]}, {line})", line)
            return f"{a}.v[{j}]", ta[1]
        raise Err(line, "cannot assign to this")

    def type_of(s, e):
        """The type of a variable, field or item, found without emitting code; None for anything else."""
        if e[0] == 'var': return s.lookup(e[2], e[1])[0]
        if e[0] == 'field':
            t = s.type_of(e[2])
            return dict(s.structs[t][0]).get(e[3]) if isinstance(t, str) and t in s.structs else None
        if e[0] == 'index':
            t = s.type_of(e[2])
            return t.val if is_map(t) else t[1] if isinstance(t, tuple) else None

    def map_at(s, m, t, e, line):
        """The entry number of m[key], for maps whose values cannot be copied out with get()."""
        key, kt = s.expr(e[3]); s.want(kt, t.key, line, "key")
        return s.temp('int', f"ox_at_{s.ctype(t, line)}(&{m}, {key}, {line})", line)

    def receiver_type(s, e):
        """type_of for the x in x.f(), which may also be an enum variant or anything else: then None or not a struct."""
        try: return s.type_of(e)
        except Err: return None

    def imported_method(s, name, receiver):
        """For x.f(): file.f when x's type is from that file and it has an f, else None."""
        t = s.result_type(receiver)
        if isinstance(t, App): t = t.base
        if not isinstance(t, str) or '.' not in t: return None
        found = f"{t.rsplit('.', 1)[0]}.{name}"
        return found if found in s.fns else None

    def result_type(s, e):
        """receiver_type, which also follows calls, so that  a.add(b).add(c)  and  file.Type(1).f()  work."""
        if e[0] != 'call': return s.receiver_type(e)
        _, _, name, args = e
        if isinstance(name, Method) and args and name not in s.fns: name = s.imported_method(name, args[0]) or name
        if name in s.structs: return name
        if name in s.fns and name not in s.generics: return s.fns[name][1]
        return None

    def place_type(s, target):
        """The type of an assignment target. The code this emits is dropped."""
        mark, n = len(s.out), s.n
        _, t = s.lvalue(target)
        del s.out[mark:]; s.n = n
        return t

    def literal_for(s, target, e, element=False):
        """A new list or map if e is a literal and the target (or its element) is one, else None."""
        if e[0] not in ('array', 'repeat', 'map'): return None
        t = s.place_type(target)
        if element: t = t[1] if is_list(t) else None
        if e[0] == 'map': return (s.new_map(t, e, e[1]), t) if is_map(t) else None
        return (s.new_list(t, e, e[1]), t) if is_list(t) else None

    def new_map(s, t, e, line):
        """A new map built from {k: v, ...}, owned by a temporary."""
        s.ctype(t, line); s.n += 1; r = f"t{s.n}"
        s.own(t, r, "{0}", line)
        s.fill_map(t, r, e)
        return r

    def once(s, e):
        """A copy of an assignment target whose index expressions are already evaluated."""
        if e[0] == 'field': return (e[0], e[1], s.once(e[2]), e[3])
        if e[0] != 'index': return e
        base = s.once(e[2])
        s.check_index(e)
        c, t = s.expr(e[3])   # an int index or a map key: checked where the copy is used
        return ('index', e[1], base, ('done', e[1], s.temp(t, c, e[1]), t))

    def block(s, body):
        s.scopes.append({})
        outer = dict(s.borrows)
        index = {}   # name -> positions of the statements that mention it, filled on first use
        for i, st in enumerate(body):
            s.rest = body[i+1:]   # where a variable declared here is used
            s.later = (body, i, index)
            s.stmt(st)
            # a name for part of a value is done with after the last statement that uses it
            for n in [n for n in s.borrows if n not in outer and not mentions(body[i+1:], n)]: del s.borrows[n]
        s.scopes.pop()
        s.borrows = outer

    def names_in(s, node):
        """The variable names written anywhere in this part of the syntax tree, worked out once per node."""
        found = s.names.get(id(node))
        if found: return found[1]
        if len(node) == 3 and node[0] == 'var' and isinstance(node[2], str): got = frozenset((node[2],))
        else:
            got = frozenset()
            for x in node:
                if isinstance(x, (tuple, list)):
                    more = s.names_in(x)
                    if not more <= got: got = got | more if got else more
        if isinstance(node, tuple): s.names[id(node)] = (node, got)   # the node is kept so its id stays its own
        return got

    def statements_using(s, n):
        """The statements after this one that mention n, without reading through all the others each time."""
        body, i, index = s.later
        if not index:
            for j, st in enumerate(body):
                for name in s.names_in(st):
                    index.setdefault(name, []).append(j)
                    if name.startswith('lambda$'): index['lambda'] = j
                if st[0] == 'let' and isinstance(st[2], str): index.setdefault(('let', st[2]), j)
        found = index.get(n, [])
        return [body[j] for j in found[bisect.bisect_right(found, i):]]

    def named(s, name):
        """The function a call names, before types are known: for x.f() the only imported f, if there is one."""
        if name in s.fns or not isinstance(name, Method): return name
        found = [k for k in s.fns if k.endswith('.' + name) and not k.startswith('$.')]
        return found[0] if len(found) == 1 else name

    def needs_list(s, n, node):
        """Whether the code in node uses n in a way only a list allows, so that  var n = [1, 2]  should make a list."""
        if isinstance(node, list): return any(s.needs_list(n, x) for x in node)
        if not isinstance(node, tuple) or n not in s.names_in(node): return False
        def is_n(x): return isinstance(x, tuple) and len(x) == 3 and x[0] == 'var' and x[2] == n
        kind = node[0]
        if kind == 'call' and len(node) == 4:
            name, args = node[2], node[3]
            if name in ('push', 'pop', 'insert', 'remove', 'extend', 'clear') and name not in s.fns and args:
                target = args[0]
                while target[0] == 'index': target = target[2]   # grid[y].push(x) needs grid to be a list of lists
                if is_n(target): return True
            if s.named(name) in s.fns: wants = [t for _, t in s.fns[s.named(name)][0]]
            elif '$.' + name in s.fns and name not in s.structs: wants = [t for _, t in s.fns['$.' + name][0]]
            elif name in s.structs: wants = [t for _, t in s.structs[name][0]]
            elif name in s.templates: wants = [t for _, t in s.templates[name][1]]
            elif name in s.variants: wants = [] if s.generic_variant(name) else s.variants[name][2]
            else: wants = []
            if any(is_list(t) and (is_n(a) or a[0] == 'call' and a[2] == 'copy' and len(a[3]) == 1 and is_n(a[3][0])) for a, t in zip(args, wants)): return True
        elif kind == 'assign' and len(node) == 5 and is_n(node[2]):
            op, e = node[3], node[4]
            if op == '+' or (not op and (e[0] == 'slice' or (e[0] == 'bin' and e[2] == '+')
                    or (e[0] == 'call' and e[2] in s.fns and is_list(s.fns[e[2]][1])))): return True
        elif kind == 'return' and len(node) == 3 and is_n(node[2]) and is_list(s.ret): return True
        elif kind == 'return' and len(node) == 3 and isinstance(node[2], tuple) and node[2][0] == 'several' and isinstance(s.ret, Several):
            if any(is_n(x) and is_list(t) for x, t in zip(node[2][2], s.ret.items)): return True
        elif kind == 'bin' and len(node) == 5 and node[2] == '+' and (is_n(node[3]) or is_n(node[4])): return True
        return any(s.needs_list(n, x) for x in node)

    def empty_type(s, n, node, pushes=False, env={}, maps=False):
        """The type of  var n = []  from the code below: a list type n is passed or returned as, else what is first pushed.
        With maps, the same for  var n = {} : a map or set type it is passed or returned as, else what is first stored."""
        if not pushes:
            return s.empty_type(n, node, 'wanted', maps=maps) or s.empty_type(n, node, 'pushed', maps=maps)
        fits = is_map if maps else is_list
        if isinstance(node, tuple):
            if n not in s.names_in(node): return None
            # names the code below introduces, so that a value pushed later can be typed
            if node[0] == 'for' and len(node) == 6: env = {**env, node[2]: 'int'}
            elif node[0] == 'each' and len(node) == 6:
                t, item, other = s.evident(node[3], env), node[2], node[5]
                if is_map(t): env = {**env, item: t.val, other: t.key} if other else {**env, item: t.key}
                else: env = {**env, other: 'int', item: 'str' if t == 'str' else t[1] if isinstance(t, tuple) else None}
            def is_n(x): return isinstance(x, tuple) and len(x) == 3 and x[0] == 'var' and x[2] == n
            if maps and pushes == 'pushed' and node[0] == 'assign' and len(node) == 5 and node[2][0] == 'index' and is_n(node[2][2]):
                key, val = s.evident(node[2][3], env), s.evident(node[4], env)
                if key is not None and val is not None: return Map(key, val)
            if maps and pushes == 'pushed' and node[0] == 'call' and len(node) == 4 and node[2] == 'push' and len(node[3]) == 2:
                into, item = node[3][0], s.evident(node[3][1], env)   # m[k].push(x)
                if into[0] == 'index' and is_n(into[2]):
                    key = s.evident(into[3], env)
                    if key is not None and item is not None: return Map(key, ('list', item))
            if node[0] == 'call' and len(node) == 4:
                name, args = node[2], node[3]
                if pushes == 'pushed' and maps:
                    if name in ('set', 'add') and not s.takes_first(name, 'm') and len(args) == (3 if name == 'set' else 2) and is_n(args[0]):
                        items = [s.evident(a, env) for a in args[1:]]
                        if None not in items: return Map(*items) if name == 'set' else Set(items[0])
                elif pushes == 'pushed':
                    if name in ('push', 'insert') and not s.takes_first(name, 'l') and len(args) > 1 and is_n(args[0]):
                        item = s.evident(args[-1], env)
                        if item is not None: return ('list', item)
                else:
                    wants = [t for _, t in s.fns[s.named(name)][0] if s.named(name) not in s.generics] if s.named(name) in s.fns else [t for _, t in s.structs[name][0]] if name in s.structs else s.variants[name][2] if name in s.variants and not s.generic_variant(name) else []
                    for a, t in zip(args, wants):
                        if is_n(a) and fits(t): return t
            elif pushes == 'wanted' and node[0] == 'return' and len(node) == 3 and isinstance(node[2], tuple):
                if is_n(node[2]) and fits(s.ret): return s.ret
                if node[2][0] == 'several' and isinstance(s.ret, Several):
                    for x, t in zip(node[2][2], s.ret.items):
                        if is_n(x) and fits(t): return t
        if isinstance(node, (tuple, list)):
            # nothing after the last part that mentions n can tell its type
            end, own = len(node), False   # env is copied once here, not once for every 'let'
            while end and not (isinstance(node[end-1], (tuple, list)) and n in s.names_in(node[end-1])): end -= 1
            for x in node[:end]:
                if isinstance(x, list) or isinstance(x, tuple) and n in s.names_in(x):   # nothing else can tell
                    found = s.empty_type(n, x, pushes, env, maps)
                    if found: return found
                if isinstance(x, tuple) and len(x) == 6 and x[0] == 'let':
                    if not own: env, own = dict(env), True
                    env[x[2]] = x[4] or s.evident(x[5], env)

    def evident(s, e, env={}):
        """The type of a pushed value when it can be told from how it is written; None otherwise."""
        k = e[0]
        if k in ('int', 'float', 'str', 'bool'): return k
        if k in ('pad', 'fixed'): return 'str'
        if k == 'not': return 'bool'
        if k == 'array' and e[2]:   # a written list, such as  m[k] = [1]
            item = s.evident(e[2][0], env)
            return item and ('list', item)
        if k == 'neg': return s.evident(e[2], env)
        if k == 'bin':
            op = e[2]
            if op in ('==', '!=', '<', '<=', '>', '>=', 'and', 'or', 'in', 'not in'): return 'bool'
            if op in BITS: return 'int'
            a, b = s.evident(e[3], env), s.evident(e[4], env)
            if 'str' in (a, b): return 'str' if op == '+' else None
            if 'float' in (a, b): return 'float'
            # a whole number written in the code may turn out to be a float, so it decides nothing alone
            if a == 'int' and not int_literal(e[3]) or b == 'int' and not int_literal(e[4]): return 'int'
            return 'int' if a == b == 'int' else None
        if k == 'var':
            if e[2] in env: return env[e[2]]
            found = s.local(e[2], e[1])
            return found[0] if found else (s.variants[e[2]][0] if e[2] in s.variants and not s.generic_variant(e[2]) else None)
        if k == 'field':
            t = s.evident(e[2], env)
            return dict(s.structs[t][0]).get(e[3]) if isinstance(t, str) and t in s.structs else None
        if k in ('index', 'slice'):
            t = s.evident(e[2], env)
            if t == 'str': return 'int' if k == 'index' else 'str'
            if k == 'slice': return t
            if is_map(t): return t.val
            return t[1] if isinstance(t, tuple) else None
        if k == 'call':
            if e[2] in s.structs: return e[2]
            if e[2] in s.variants: return None if s.generic_variant(e[2]) else s.variants[e[2]][0]
            if e[2] in s.fns:
                if e[2] in s.generics: return None
                ret = s.fns[e[2]][1]
                return None if isinstance(ret, Several) else ret
            if e[2] in ('str', 'upper', 'lower', 'trim', 'join', 'chr', 'replace', 'repeat', 'format_time'): return 'str'
            if e[2] in ('len', 'int'): return 'int'
            if e[2] == 'get' and len(e[3]) == 3: return s.evident(e[3][2], env)   # the fallback has the value's type
            if e[2] == 'pop' and len(e[3]) == 1:
                t = s.evident(e[3][0], env)
                return t[1] if isinstance(t, tuple) else None
            if e[2] in ('float', 'sqrt'): return 'float'
            if e[2] == 'split' or e[2] == 'list_dir' and s.builtin('list_dir'): return ('list', 'str')

    def oversized(s, e, line):
        """[x; n] that would not fit on the stack as an array, so  var seen = [false; 10_000_000]  makes a list."""
        return e[0] == 'repeat' and isinstance(e[3], int) and s.array_bytes(e, line) > MAX_BYTES

    def array_bytes(s, e, line):
        """About how much room the written array needs; 0 when it cannot be an array at all."""
        if e[0] == 'repeat': return s.array_bytes(e[2], line) * e[3] if isinstance(e[3], int) else 0
        if e[0] == 'array': return s.array_bytes(e[2][0], line) * len(e[2]) if e[2] else 0
        t = s.peek_type(e)
        if t is None or s.owns(t): return 0
        s.ctype(t, line)
        return s.sizes[t]

    def list_of(s, e):
        """The list type for an untyped [a, b, c] or [x; n]."""
        items = e[2] if e[0] == 'array' else [e[2]]
        if items[0][0] in ('array', 'repeat'):
            row = next((x for x in items if x[2] != []), None)   # an empty row takes its type from another
            if row is None: raise Err(e[1], "empty rows need a type, like  var grid: [[int]] = [[], []]")
            return ('list', s.list_of(row))
        if any(x[0] == 'float' for x in items): return ('list', 'float')
        return ('list', s.peek_type(items[0]))

    def mark(s, line):
        """With --debug, notes that the C which follows comes from this line; 0 means from no line. See debug_lines()."""
        if s.debug: s.emit(f'\x01{int(line)}')

    def at_line(s, line):
        """With --trace, records which line the function is on. Not in a parallel loop, whose threads share the record."""
        if s.traced and not s.par: s.emit(f'ox_here.line = {int(line)};')

    def stmt(s, st):
        outer, s.at = s.at, st[1]
        s.mark(s.at)
        s.at_line(s.at)
        s.statement(st)
        s.at = outer
        s.mark(outer)

    def debug_lines(s, code):
        """Turns the notes left by mark() into #line directives, so a debugger shows and steps through .og files."""
        out, at = [], None
        for text in code.split('\n'):
            if text.startswith('\x01'):
                number, line = divmod(int(text[1:]), SPAN)
                path = s.debug[number][0]
                if line and path != '<built-in>':
                    at = (line, os.path.abspath(path).replace('\\', '/').replace('"', '\\"'))
                elif at:   # back to the C file itself
                    at = None
                    out.append(f'#line {len(out) + 2} "oxygen.c"')
                continue
            if at and text and not text.startswith('#'): out.append(f'#line {at[0]} "{at[1]}"')
            out.append(text)
        return '\n'.join(out)

    def name_part(s, n, mut, ty, e, line):
        """let item = items[0]  or  let tags = user.tags, where that holds a list or map: nothing is copied.
        The name reads the part where it is, and the variable it belongs to cannot change while the name is used."""
        root = e
        while root[0] in ('field', 'index'): root = root[2]
        if root is e or root[0] != 'var': return False
        t = s.type_of(e)
        if t is None or not s.owns(t): return False
        if mut: raise Err(line, f"'var' cannot name a part of '{root[2]}', which would be a copy: use let to read it, or var {n} = copy(...)")
        if ty is not None: s.want(t, ty, line, f"'{n}'")
        c, t = s.expr(e, look=True)
        s.n += 1; part = f"t{s.n}"
        s.emit(f"__attribute__((unused)) {s.ctype(t, line)} {part} = {c};")   # owns nothing, so nothing frees it
        s.declare(n, t, False, line, True)   # reached through a pointer, like a name bound by 'match'
        s.emit(f"__attribute__((unused)) {s.ctype(t, line)} *o_{n} = &{part};")
        s.borrows[n] = s.parts[n] = s.parts.get(root[2], root[2])
        return True

    def named_function(s, e):
        """For  let op = double : the value of your own function's name, or e unchanged when it is something else."""
        if e[0] != 'var' or e[2].startswith('lambda$') or s.local(e[2], e[1]) or s.prefix + e[2] not in s.fns or e[2] in s.consts or e[2] in s.variants: return e
        c, t = s.func_value(e, 'fn(...)', e[1])
        return ('done', e[1], c, Stored(t.args, t.ret))

    def statement(s, st):
        k, line = st[0], st[1]
        if k == 'let':
            _, _, n, mut, ty, e = st
            if ty is None: e = s.named_function(e)
            if ty is not None: s.ctype(ty, line)
            if s.name_part(n, mut, ty, e, line): return
            if is_map(ty) and e[0] not in ('call', 'try'):
                if e[0] != 'map': raise Err(line, "start a map with {}; maps cannot be copied")
                s.own(ty, f"o_{n}", "{0}", line)
                s.fill_map(ty, f"o_{n}", e)
                s.declare(n, ty, mut, line)
                return
            if ty is None and e[0] == 'map' and e[2]:   # the first pair gives the type
                key, val = e[2][0]
                mt = Set(s.peek_type(key)) if val is None else Map(s.peek_type(key), s.peek_type(val))
                s.ctype(mt, line)
                s.own(mt, f"o_{n}", "{0}", line)
                s.fill_map(mt, f"o_{n}", e)
                s.declare(n, mt, mut, line)
                return
            if is_list(ty) and e[0] not in ('call', 'try', 'slice', 'bin'):
                if e[0] not in ('array', 'repeat'): raise Err(line, "start a list with [], [a, b, c] or [x; n]; lists cannot be copied by assignment, use copy(xs)")
                s.own(ty, f"o_{n}", "{0}", line)
                s.fill(ty, f"o_{n}", e, line)
                s.declare(n, ty, mut, line)
                return
            # [a, b, c] is a fixed-size array, unless the code below uses it as a list or its size is only known at run time
            if (ty is None and (e[0] == 'array' and e[2] and e[2][0][0] != 'map' or e[0] == 'repeat' and e[2][0] != 'map')
                    and (runtime_sized(e) or jagged(e) or s.oversized(e, line) or s.needs_list(n, s.statements_using(n)))):
                ty = s.list_of(e)
                s.ctype(ty, line)
                s.own(ty, f"o_{n}", "{0}", line)
                s.fill(ty, f"o_{n}", e, line)
                s.declare(n, ty, mut, line)
                return
            if ty is None and e[0] == 'array' and e[2] and e[2][0][0] not in ('array', 'repeat', 'map'):
                item = s.peek_type(e[2][0])
                if s.owns(item):   # an array cannot hold these, so it is a list
                    ty = ('list', item)
                    s.own(ty, f"o_{n}", "{0}", line)
                    s.fill(ty, f"o_{n}", e, line)
                    s.declare(n, ty, mut, line)
                    return
            if ty is None and e[0] == 'array' and e[2] and e[2][0][0] == 'map' and e[2][0][2]:   # a list of maps
                key, val = e[2][0][2][0]
                ty = ('list', Set(s.peek_type(key)) if val is None else Map(s.peek_type(key), s.peek_type(val)))
                s.ctype(ty, line)
                s.own(ty, f"o_{n}", "{0}", line)
                s.fill(ty, f"o_{n}", e, line)
                s.declare(n, ty, mut, line)
                return
            if ty is None and (e == ('array', line, []) or e == ('map', line, [])):
                ty = s.empty_type(n, s.rest, maps=e[0] == 'map')
                if ty is not None:
                    s.ctype(ty, line)
                    s.own(ty, f"o_{n}", "{0}", line)
                    s.declare(n, ty, mut, line)
                    return
            if e == ('array', line, []): raise Err(line, "an empty list needs a type, like  var xs: [int] = []")
            c, t = s.expr(e, ty)
            if s.owns(t) and not s.fresh(e): s.no_copy(t, line)
            if t is None and e[0] == 'call' and e[2] in ('sort', 'sort_by', 'reverse') and e[2] not in s.fns:
                how = {'sort': 'write sorted(xs) for a new list', 'reverse': 'write reversed(xs) for a new list', 'sort_by': 'copy the list first, then sort the copy'}[e[2]]
                raise Err(line, f"'{e[2]}' changes the list itself and returns nothing: {how}")
            if t is None: raise Err(line, "nothing to store: that function returns no value")
            if ty is not None: s.want(t, ty, e[1], f"'{n}'")
            s.declare(n, t, mut, line)
            if s.owns(t): s.own(t, f"o_{n}", s.take(t, c, line), line)
            elif s.counted(t): s.hold(t, f"o_{n}", c, line)
            else: s.emit(f"__attribute__((unused)) {s.ctype(t, line)} o_{n} = {c};")
        elif k == 'lets':
            _, _, names, mut, values = st
            for n in names:   # as in a single let, a new name cannot be used on the right
                if n != '_' and any(mentions(v, n) for v in values): raise Err(line, f"'{n}' is new here and cannot be used on the right")
            for n, v in zip(names, values):
                if n == '_': s.unpacking = v; s.expr(v)
                else: s.stmt(('let', line, n, mut, None, v))
        elif k in ('unpack', 'split'):
            names, value = st[2], st[-1]
            s.unpacking = value
            c, t = s.expr(value)
            if isinstance(t, tuple): raise Err(line, f"a list is not split into names: write  let parts = ...  and then parts[0], parts[1]")
            if not isinstance(t, Several): raise Err(line, f"the left side has {len(names)} names, but the right side gives one value")
            if len(t.items) != len(names): raise Err(line, f"the left side has {len(names)} names, but the function returns {len(t.items)} values")
            s.n += 1; v = f"t{s.n}"
            if s.owns(t): s.own(t, v, s.take(t, c, line), line)
            elif s.counted(t): s.hold(t, v, c, line)
            else: s.emit(f"{s.ctype(t, line)} {v} = {c};")
            parts = [('field', line, ('done', line, v, t), str(i)) for i in range(len(names))]
            if s.owns(t):   # lists and maps are moved out of the result, one target at a time
                for i, (n, ft, part) in enumerate(zip(names, t.items, parts)):
                    if (n == '_') if k == 'unpack' else (n[0] == 'var' and n[2] == '_'): continue
                    if s.owns(ft):
                        s.n += 1; held = f"t{s.n}"
                        s.own(ft, held, s.take(ft, f"{v}.f_{i}", line), line)
                        part = ('moved', line, held, ft)
                    if k == 'split': s.stmt(('assign', line, n, '', part))
                    elif s.owns(ft):
                        s.declare(n, ft, st[3], line)
                        s.own(ft, f"o_{n}", s.take(ft, held, line), line)
                    else: s.stmt(('let', line, n, st[3], None, part))
            elif k == 'unpack':
                for n, part in zip(names, parts):
                    if n != '_': s.stmt(('let', line, n, st[3], None, part))
            else:
                kept = [(n, p) for n, p in zip(names, parts) if n[0] != 'var' or n[2] != '_']
                if kept: s.stmt(('multi', line, [n for n, _ in kept], [p for _, p in kept]))
        elif k == 'multi':
            _, _, targets, values = st
            types = [s.place_type(t) for t in targets]   # also rejects a 'let' before any code runs
            if any(s.owns(t) for t in types): raise Err(line, "lists and maps cannot be assigned several at once")
            s.emit("{"); s.scopes.append({}); held = []
            for t, e in zip(types, values):
                c, vt = s.expr(e, t if int_literal(e) else None)
                s.want(vt, t, line, "assignment")
                v = s.temp(t, c, line)
                if s.counted(t):   # keeps the old string alive while its variable is replaced
                    s.n += 1; kept = f"t{s.n}"; s.hold(t, kept, v, line); v = kept
                held.append(('done', line, v, t))
            for target, v in zip(targets, held): s.stmt(('assign', line, target, '', v))
            s.scopes.pop(); s.emit("}")
        elif k == 'assign':
            _, _, target, op, e = st
            if target[0] == 'field' and isinstance(s.type_of(target), Func):
                if op: raise Err(line, f"'{op}=' does not work on a function")
                e = ('done', line, *s.stored_function(e, s.type_of(target), line))
            if not op and target[0] == 'var' and s.local(target[2], line) and isinstance(s.local(target[2], line)[0], Func): e = s.named_function(e)
            if not op and target[0] == 'var' and target[2] not in s.consts and not s.local(target[2], line):
                near = did_you_mean(target[2], [v for sc in s.scopes for v in sc])
                raise Err(line, f"unknown variable '{target[2]}'" + (near or f": declare a new one with  var {target[2]} = ..."))
            if s.par and target[0] == 'var' and target[2] in s.par[1]:
                if op != '+': raise Err(line, f"use += with sum variable '{target[2]}'")
                vt, _, v = s.lookup(target[2], line)
                c, t = s.expr(e, vt)
                s.want(t, vt, line, "sum")
                s.emit(f"{v} = ox_add({v}, {c}, {line});" if t == 'int' else f"{v} += {c};")
                return
            # s += x, or s = s + x + y, grows the variable's own buffer, unless a part can change s while it is being worked out
            parts, left = [], e
            if op == '+': parts, left = [e], target
            elif not op:
                while left[0] == 'bin' and left[2] == '+': parts.insert(0, left[4]); left = left[3]
            if (parts and target[0] == 'var' and left[0] == 'var' and left[2] == target[2]
                    and s.lookup(target[2], line)[0] == 'str' and not s.changed_by(parts, target[2])):
                vals = []
                for p in parts:   # all of them first, so that s = s + a + s sees the old s
                    c, t = s.expr(p)
                    if t != 'str': raise Err(line, f"'+' needs matching types, got str and {tname(t)}")
                    vals.append(c)
                l, _ = s.lvalue(target)
                for c in vals: s.emit(f"ox_append(&{l}, {c}, {line});")
                return
            more = e if op == '+' else None
            if (not op and e[0] == 'bin' and e[2] == '+' and target[0] == 'var' and e[3][0] == 'var' and e[3][2] == target[2]
                    and not s.changed_by(e[4], target[2])): more = e[4]
            if more is not None and is_list(s.type_of(target)):
                s.extend(target, more, line, "+=" if op else "'+'")
                return
            if op:
                target = s.once(target)   # the target is read and then written: run its indexes only once
                # m[k] += x on a number: find the entry once, then change it where it is
                held = s.type_of(target[2]) if target[0] == 'index' else None
                if plain(e) and is_map(held) and held.val in ('int', 'float'):
                    l, lt = s.lvalue(target)
                    s.scopes[-1]['%old'] = (lt, False, l)
                    v, t = s.expr(('bin', line, op, ('var', line, '%old'), e)); del s.scopes[-1]['%old']
                    s.want(t, lt, line, "assignment")
                    s.emit(f"{l} = {v};")
                    return
                e = ('bin', line, op, target, e)
            # m[k] = v adds or replaces, like set(). While a loop is reading the keys of m, it only replaces.
            if (not op and target[0] == 'index' and is_map(s.type_of(target[2]))
                    and s.reading.get(root_name(target[2])) != 'keys'):
                s.map_call('set', line, [target[2], target[3], e])
                return
            # left = Bin(op, [left, right]): the old value moves into the new one that replaces it
            if not op and target[0] == 'var' and s.owns(s.lookup(target[2], line)[0]):
                if uses(e, target[2]) == 1:
                    s.lvalue(target)   # it must be changeable before anything is taken out of it
                    e = s.move_in(e, lambda n: n == target[2], line)
            new = s.literal_for(target, e)
            c, t = new or s.expr(e, s.place_type(target) if int_literal(e) or s.builds(e) else None)
            v = s.temp(t, c, line) if t is not None else None
            l, lt = s.lvalue(target)
            s.want(t, lt, e[1], "assignment")
            if s.owns(lt):
                if not new and not s.fresh(e): s.no_copy(lt, line)
                s.emit(f"ox_free_{s.ctype(lt, line)}(&{l});")
                s.emit(f"{l} = {v}; {c} = ({s.ctype(lt, line)}){{0}};")
            elif s.counted(lt):
                s.retain(lt, v, line)   # before the release, in case both are the same string
                s.emit(f"ox_free_{s.ctype(lt, line)}(&{l}); {l} = {v};")
            else: s.emit(f"{l} = {v};")
        elif k == 'expr': s.unpacking = st[2]; s.expr(st[2])
        elif k == 'give':   # the value of one arm of a 'match' used as a value
            r, got = s.giving
            v, vt = s.expr(st[2], got)
            if vt is None: raise Err(line, "an arm of this 'match' has no value")
            if s.owns(vt): raise Err(line, "a 'match' cannot give a list or map as a value; use a match statement")
            if got is not None: s.want(vt, got, line, "all arms of 'match' must have the same type")
            s.giving[1] = vt
            if s.counted(vt): s.retain(vt, v, line)
            s.emit(f"{r} = {v};")
        elif k == 'if':
            c, t = s.expr(st[2]); s.want(t, 'bool', st[2][1], "'if' condition")
            s.emit(f"if ({c}) {{"); s.block(st[3]); s.emit("} else {"); s.block(st[4]); s.emit("}")
        elif k == 'match':
            c, t = s.expr(st[2])
            if t in ('int', 'str'): return s.match_value(c, t, st[3], line)
            if not (isinstance(t, str) and t in s.enums): raise Err(line, f"match needs an enum, int or str, not {tname(t)}")
            # An enum without lists is copied, so an arm can change the matched variable.
            # One with a list cannot be copied: this is a borrow, and the variable is locked until the match ends.
            r = s.temp(t, c, line)
            was = s.reading
            if s.owns(t) and root_name(st[2]): s.reading = {**was, root_name(st[2]): 'match'}
            left = [v for v, _ in s.enums[t][0]]
            for n, (l, v, binds, body) in enumerate(st[3]):
                if v is None:
                    if n < len(st[3]) - 1: raise Err(l, "'else' must be the last arm")
                    if not left: raise Err(l, "'else' is never reached: every variant is already listed")
                    left = []
                    s.emit("} else {" if n else "{"); s.block(body)
                    continue
                several = isinstance(v, tuple)
                if several and (binds or any(x[0] != 'var' for x in v[1])):
                    raise Err(l, "an arm with several variants lists only their names, without ( ): give a variant whose values you need its own arm")
                tags = []
                for v in ([x[2] for x in v[1]] if several else [v]):
                    # the value says which enum is meant, so an imported one's variants need no file name
                    if not any(v == w for w, _ in s.enums[t][0]): v = next((w for w, _ in s.enums[t][0] if w.endswith('.' + v)), v)
                    if v not in left:
                        raise Err(l, f"'{v}' is matched twice" if any(v == w for w, _ in s.enums[t][0]) else f"{t} has no variant '{v}'")
                    left.remove(v)
                    _, tag, types = s.variant(v, t)
                    tags.append(f"{r}.tag == {tag}")
                    if not several and len(binds) != len(types): raise Err(l, f"'{v}' holds {nvalues(len(types))}, got {len(binds)} names")
                if several: types = []
                # not a C switch, so that break and continue still act on the loop
                test = f"if ({' || '.join(tags)}) " if n < len(st[3]) - 1 else ""
                s.emit(("} else " if n else "") + test + "{")
                s.scopes.append({})
                for i, (b, bt) in enumerate(zip(binds, types)):
                    ref = s.owns(bt)   # a list stays where it is: the name points at it
                    s.declare(b, bt, False, l, ref)
                    star, amp = ('*', '&') if ref else ('', '')
                    s.emit(f"__attribute__((unused)) {s.ctype(bt, l)} {star}o_{b} = {amp}{r}.u.v_{v.replace('.', '$')}.a{i};")
                s.block(body); s.scopes.pop()
            s.reading = was
            if left: raise Err(line, f"match is missing {', '.join(left)}")
            s.emit("}")
        elif k == 'while':
            s.emit("for (;;) {")
            c, t = s.expr(st[2]); s.want(t, 'bool', st[2][1], "'while' condition")
            s.emit(f"if (!{c}) break;")
            s.loops += 1; s.block(st[3]); s.loops -= 1; s.emit("}")
        elif k == 'for':
            _, _, n, a, b, body = st
            ca, ta = s.expr(a); s.want(ta, 'int', line, "range start")
            lo = s.temp('int', ca, line)
            cb, tb = s.expr(b); s.want(tb, 'int', line, "range end")
            hi = s.temp('int', cb, line)
            s.scopes.append({}); s.declare(n, 'int', False, line)
            s.emit(f"for (int64_t o_{n} = {lo}; o_{n} < {hi}; o_{n}++) {{")
            s.loops += 1; s.block(body); s.loops -= 1; s.emit("}"); s.scopes.pop()
        elif k == 'step':
            _, _, n, a, b, step, body = st
            ca, ta = s.expr(a); s.want(ta, 'int', line, "range start")
            lo = s.temp('int', ca, line)
            cb, tb = s.expr(b); s.want(tb, 'int', line, "range end")
            hi = s.temp('int', cb, line)
            cs, ts = s.expr(step); s.want(ts, 'int', line, "step")
            by = s.temp('int', cs, line)
            try: zero = s.folded(step) == 0
            except Err: zero = False
            if zero: raise Err(line, "a step cannot be 0")
            s.emit(f"if (!{by}) ox_die(\"step is 0\", {line});")
            s.n += 1; end = f"t{s.n}"
            s.scopes.append({}); s.declare(n, 'int', False, line)
            # the next value may not fit in an int, which also ends the loop
            s.emit(f"for (int64_t o_{n} = {lo}, {end} = 0; !{end} && ({by} > 0 ? o_{n} < {hi} : o_{n} > {hi}); {end} = __builtin_add_overflow(o_{n}, {by}, &o_{n})) {{")
            s.loops += 1; s.block(body); s.loops -= 1; s.emit("}"); s.scopes.pop()
        elif k == 'each':
            _, _, n, seq, body, first = st   # first: the index or map key in  for first, n in seq
            changing = isinstance(n, Changing)   # for var x in xs: x is the item itself
            if changing:
                root = root_name(seq)
                if root is None: raise Err(line, "'for var' changes the items of a variable: store the list in a 'var' first")
                c, t = s.lvalue(seq)
                if not isinstance(t, tuple): raise Err(line, f"'for var' needs a list or array, not {tname(t)}")
                # the place is worked out once: in  for var x in grid[k]  the body may change k
                s.n += 1; place = f"t{s.n}"
                s.emit(f"__typeof__({c}) *{place} = &({c});")
                c = f"(*{place})"
                if any(root in s.names_in(x) for x in body):
                    raise Err(line, f"'{root}' cannot be named inside  for var {n} in ... , which is changing its items: use '{n}', or loop over positions with  for i in 0..len(...)")
            else: c, t = s.expr(seq)
            if t == 'str':
                # c is a counted copy if seq can change, so the loop keeps reading the text it started with
                s.n += 1; i = f"t{s.n}"
                s.scopes.append({}); s.declare(n, 'str', False, line)
                if first: s.declare(first, 'int', False, line)
                s.emit(f"for (int64_t {i} = 0, {i}n; {i} < {c}.len; {i} += {i}n) {{")
                s.emit(f"{i}n = ox_char_len({c}, {i});")
                s.emit(f"__attribute__((unused)) ox_str o_{n} = {{{c}.p + {i}, {i}n, {c}.rc}};")
                if first: s.emit(f"__attribute__((unused)) int64_t o_{first} = {i};")   # its byte position
                s.loops += 1; s.block(body); s.loops -= 1; s.emit("}"); s.scopes.pop()
                return
            if not isinstance(t, tuple) and not is_map(t):
                raise Err(line, f"'for' needs a range (0..n), a list, an array or a map (or a str), not {tname(t)}")
            # the elements are borrowed, so the list, array or map is locked until the loop ends
            was = s.reading
            held = root_name(seq)   # a loop over a map only needs its set of keys to stay the same
            pairs = first and is_map(t)
            if pairs and is_set(t): raise Err(line, "a set gives one value: write  for x in s")
            if is_map(t): data, count, et = f"{c}.keys", f"{c}.used", t.key   # one name gets the keys
            else: data, count, et = *((f"{c}.data", f"{c}.len") if is_list(t) else (f"{c}.v", t[2])), t[1]
            if pairs: et = t.val
            ref = changing or s.byref(et, line)   # large values and lists stay where they are
            # a value that stays where it is must not be replaced under the loop, so then the whole map is locked
            if held: s.reading = {**was, held: was.get(held, 'keys') if is_map(t) and not (pairs and ref) else 'for'}
            s.n += 1; i = f"t{s.n}"
            s.scopes.append({})
            s.declare(n, et, changing, line, ref)
            outer = s.items
            if seq[0] == 'var' and isinstance(t, tuple) and not changing: s.items = {**outer, n: seq[2]}
            if first: s.declare(first, t.key if pairs else 'int', False, line)
            star, amp = ('*', '&') if ref else ('', '')
            s.emit(f"for (int64_t {i} = 0; {i} < {count}; {i}++) {{")
            if is_map(t): s.emit(f"if ({c}.dead[{i}]) continue;")
            if pairs: s.emit(f"__attribute__((unused)) {s.ctype(t.key, line)} o_{first} = {c}.keys[{i}];")
            elif first: s.emit(f"__attribute__((unused)) int64_t o_{first} = {i};")
            src = f"{c}.vals[{i}]" if pairs else f"{data}[{i}]"
            # a map value can be replaced inside the loop, so a str in it is held until the turn ends
            if pairs and s.counted(et): s.hold(et, f"o_{n}", src, line)
            else: s.emit(f"__attribute__((unused)) {s.ctype(et, line)} {star}o_{n} = {amp}{src};")
            s.loops += 1; s.block(body); s.loops -= 1; s.emit("}"); s.scopes.pop()
            s.reading, s.items = was, outer
        elif k == 'parallel':
            _, _, n, a, b, sums, body = st
            if s.par: raise Err(line, "parallel loops cannot be nested")
            ca, ta = s.expr(a); s.want(ta, 'int', line, "range start")
            lo = s.temp('int', ca, line)
            cb, tb = s.expr(b); s.want(tb, 'int', line, "range end")
            hi = s.temp('int', cb, line)
            clauses = ''
            for v in sums:
                t, mut, c = s.lookup(v, line)
                if not mut or t not in ('int', 'float'): raise Err(line, f"sum '{v}' must be an int or float 'var'")
                clauses += f" reduction({'oxadd' if t == 'int' else '+'}:{c})"
            s.emit("#pragma omp parallel\nox_guard();")
            s.emit(f"#pragma omp parallel for schedule(guided){clauses}")
            old = s.loops; s.par = (len(s.scopes), set(sums)); s.loops = 0
            s.scopes.append({}); s.declare(n, 'int', False, line)
            s.emit(f"for (int64_t o_{n} = {lo}; o_{n} < {hi}; o_{n}++) {{")
            s.loops = 1; s.par_depth = 1; s.block(body); s.emit("}"); s.scopes.pop()
            s.loops, s.par = old, None
        elif k in ('break', 'continue'):
            if k == 'break' and s.par and s.loops == 1: raise Err(line, "cannot break out of a parallel loop")
            if not s.loops: raise Err(line, f"'{k}' outside a loop")
            s.emit(k + ';')
        elif k == 'return':
            if s.par: raise Err(line, "cannot return from inside a parallel loop")
            if st[2] is None:
                s.want(None, s.ret, line, "return"); s.emit("return;")
            elif s.ret == 'infer':   # the first return of an anonymous function without '->' gives its type
                c, t = s.expr(st[2])
                if t is None or isinstance(t, (Several, Func)) or s.owns(t): raise Err(line, "write the result type of this anonymous function, as in  fn(x: int) -> [int] { ... }")
                s.ret = t
                if s.counted(t): s.retain(t, c, line)
                s.emit(f"return {c};")
            elif (isinstance(s.ret, Several) or st[2][0] == 'several') and not (isinstance(s.ret, Several) and s.owns(s.ret)):
                e = st[2]
                if e[0] == 'several':
                    count = len(s.ret.items) if isinstance(s.ret, Several) else 1
                    if len(e[2]) != count: raise Err(line, f"this function returns {count} value{'s' if count > 1 else ''}, not {len(e[2])}" + (": write -> (type, type)" if count == 1 else ""))
                    e = ('call', line, s.ret, e[2])
                s.unpacking = e
                c, t = s.expr(e, s.ret); s.want(t, s.ret, line, "return")
                if s.counted(t): s.retain(t, c, line)
                s.emit(f"return {c};")
            elif s.owns(s.ret):
                def local(n):   # a variable of this function, not a parameter or a borrowed item
                    found = next((sc[n] for sc in s.scopes if n in sc), None)
                    return bool(found) and s.owns(found[0]) and found[2].startswith('o_') and n not in s.reading and n not in s.borrows.values()
                e = st[2]
                if e[0] == 'several':
                    if len(e[2]) != len(s.ret.items): raise Err(line, f"this function returns {len(s.ret.items)} values, not {len(e[2])}")
                    items = []
                    for x, it in zip(e[2], s.ret.items):
                        if not s.owns(it):   # worked out first, so  return out, len(out)  can still read out
                            c, t = s.expr(x, it); s.want(t, it, line, "return")
                            x = ('done', line, s.temp(it, c, line), it)
                        items.append(x)
                    e = ('call', line, s.ret, items)
                e = s.move_in(e, local, line)
                s.unpacking = e
                if is_list(s.ret) and e[0] in ('array', 'repeat'): r = s.new_list(s.ret, e, line)   # a literal: build a new list
                elif is_map(s.ret) and e[0] == 'map':
                    s.n += 1; r = f"t{s.n}"
                    s.own(s.ret, r, "{0}", line)
                    s.fill_map(s.ret, r, e)
                else:
                    r, t = s.expr(e, s.ret); s.want(t, s.ret, line, "return")
                    if e[0] not in ('var', 'call', 'try', 'slice', 'bin'): s.no_copy(t, line)
                    if e[0] == 'var' and e[2] in s.parts: raise Err(line, f"cannot return '{e[2]}', which is part of '{s.parts[e[2]]}': return copy({e[2]})")
                    if e[0] == 'var' and r.startswith('(*'): raise Err(line, f"cannot return parameter or matched value '{e[2]}', which the caller still owns: return copy({e[2]})")
                s.emit(f"return {s.take(s.ret, r, line)};")
            else:
                c, t = s.expr(st[2], s.ret); s.want(t, s.ret, st[2][1], "return")
                if s.counted(t): s.retain(t, c, line)   # the caller's reference
                s.emit(f"return {c};")

    def match_value(s, c, t, arms, line):
        """match on an int or str: each arm lists constant values, and 'else' takes the rest."""
        if not arms or arms[-1][1] is not None: raise Err(line, f"a match on {tname(t)} must end with an 'else' arm")
        r, seen = s.temp(t, c, line), set()
        fold = Parser([]); fold.consts = s.consts
        for n, (l, v, binds, body) in enumerate(arms):
            if v is None:
                if n < len(arms) - 1: raise Err(l, "'else' must be the last arm")
                s.emit("} else {" if n else "{"); s.block(body)
                continue
            if binds: raise Err(l, f"a value of a match on {t} takes no ()")
            tests = []
            for e in (v[1] if isinstance(v, tuple) else [('var', l, v)]):
                if e[0] == 'var' and e[2] not in s.consts: raise Err(l, f"'{e[2]}' is not a constant: a match arm takes values such as {'1' if t == 'int' else chr(34) + 'quit' + chr(34)}")
                vt, value = fold.fold(e)
                if vt != t: raise Err(l, f"match arm: expected {t}, got {vt}")
                if value in seen: raise Err(l, f"{value} is matched twice")
                seen.add(value)
                if t == 'int': tests.append(f"{r} == " + ("INT64_MIN" if value == -2**63 else f"INT64_C({value})"))
                else:
                    lit = value.replace('?', '\\?')
                    tests.append(f"ox_str_eq({r}, (ox_str){{{lit}, sizeof {lit} - 1, 0}})")
            s.emit(("} else " if n else "") + f"if ({' || '.join(tests)}) {{")
            s.block(body)
        s.emit("}")

    def sort_by(s, line, args):
        """sort_by(xs, key): key is the name of a function from one item to an int, float or str.
        Each key is worked out once, and items with equal keys keep their order."""
        if len(args) != 2: raise Err(line, "'sort_by' takes a list or array and the name of a function")
        f = key_name(args[1])
        if f not in s.fns and f in AS_VALUE and s.builtin(f) and not s.local(f, line): f = s.builtin_function(f, line)   # sort_by(words, len)
        if f not in s.fns: raise Err(line, "sort_by() needs the name of a function as its second value, as in sort_by(people, age)" + (did_you_mean(f, s.fns) if f else ''))
        if s.par and f in s.serial: raise Err(line, f"'{f}' calls {s.serial[f]}(), which is not allowed inside a parallel loop")
        l, t = s.lvalue(args[0])
        if not isinstance(t, tuple): raise Err(line, f"sort_by() needs a list or array, not {tname(t)}")
        if f in s.generics: raise Err(line, f"'{f}' is generic: sort_by() needs an ordinary function")
        if 'lambda$' in f:
            fn, env, ft = s.closure(f, line, Func([t[1]], 'OxKey'), {'OxKey'})
            params, key = [('', a) for a in ft.args], ft.ret
        else: fn, params, key = 'fn_' + f.replace('.', '$'), s.fns[f][0], s.fns[f][1]
        if len(params) != 1 or params[0][1] != t[1] or s.var_params[f]:
            raise Err(line, f"'{f}' must take one {tname(t[1])} (not 'var') to be the key in sort_by()")
        if key not in ('int', 'float', 'str'): raise Err(line, f"'{f}' must return int, float or str to be the key in sort_by()")
        data, count = (f"{l}.data", f"{l}.len") if is_list(t) else (f"{l}.v", t[2])
        s.n += 1; k, old, i, n = (f"{x}{s.n}" for x in ('keys', 'old', 'i', 'n'))
        item = f"{'&' if s.byref(t[1], line) else ''}{data}[{i}]"
        ck = PRIM[key]
        if 'lambda$' in f:
            if s.par and any(isinstance(ct, Func) for ct, _, _ in s.captured(f).values()): raise Err(line, "a function value cannot be used inside a parallel loop")
            item = f"{env}, {item}"
        s.emit(f"if ({count} > 1) {{")
        s.emit(f"int64_t {n} = {count};")
        s.emit(f"ox_key_{ck} *{k} = ox_list_alloc({n}, sizeof *{k}, {line});")
        s.emit(f"for (int64_t {i} = 0; {i} < {n}; {i}++) {{ {k}[{i}].key = {fn}({item}); {k}[{i}].at = {i}; }}")
        s.emit(f"ox_sort_by_{ck}({k}, {n});")
        s.emit(f"__typeof__(*{data}) *{old} = ox_list_alloc({n}, sizeof *{old}, {line});")
        s.emit(f"memcpy({old}, {data}, (size_t){n} * sizeof *{old});")
        drop = f" ox_free_ox_str(&{k}[{i}].key);" if key == 'str' else ''
        s.emit(f"for (int64_t {i} = 0; {i} < {n}; {i}++) {{ {data}[{i}] = {old}[{k}[{i}].at];{drop} }}")
        s.emit(f"free({old}); free({k});"); s.emit("}")
        return '', None

    def std_types(s):
        """Adds FileRead or FileWrite, only to a program that calls try_read_file or try_write_file, so others stay free to use these names."""
        added = set()
        for call, (enum, variants) in STD.items():
            users = [line for n, (_, _, body, line) in s.fns.items() if ('.' in n or call not in s.fns) and call in called(body)]
            if not users or call in s.structs: continue
            names = (enum, *(v for v, _ in variants))
            taken = [(n, entry[-1]) for table in (s.fns, s.structs, s.enums, s.consts) for n, entry in table.items() if n in names]
            taken += [(v, line) for vs, line in s.enums.values() for v, _ in vs if v in names]
            if taken: raise Err(taken[0][1], f"'{taken[0][0]}' is used by {call}(); pick another name")
            s.enums[enum] = (variants, users[0])
            added.update(names)
        return added

    def prelude(s):
        """Adds Option and Result. Returns their variants, which imported files can then see too."""
        taken = {*s.fns, *s.structs, *s.templates, *s.consts, *s.handles, *s.variants, *s.enum_templates, *(n for n in s.enums if not isinstance(n, App))}
        added = set()
        for n, (names, variants) in PRELUDE.items():
            if taken & {n, *(v for v, _ in variants)}: continue
            s.enum_templates[n] = (names, variants, 0)
            for tag, (v, types) in enumerate(variants): s.variants[v] = (n, tag, types); added.add(v)
        return added

    def program(s, testing=False):
        """testing: main() is replaced by one that runs the test whose number is the first argument."""
        std = s.std_types()
        for n, names in s.generics.items():
            params, line = s.fns[n][0], s.fns[n][3]
            for t in names:
                if t in PRIM or t in RESERVED or t in s.fns or t in s.structs or t in s.enums: raise Err(line, f"'{t}' is already taken: name the type parameter differently")
                if not any(t in type_names(pt) for _, pt in params): raise Err(line, f"type parameter {t} of '{n}' must appear in a parameter, so a call can tell what it is")
        for n, (_, ret, _, line) in s.fns.items():
            if isinstance(ret, Several) and n not in s.generics:
                for t in ret.items:
                    s.ctype(t, line)
                s.structs[ret] = ([(str(i), t) for i, t in enumerate(ret.items)], line)
        declared = {n: e for n, e in s.enums.items() if not isinstance(n, App)}   # not the Option[int] made so far
        for n, (variants, line) in declared.items():
            if n in PRIM or n in RESERVED or n in s.fns or n in s.structs: raise Err(line, f"'{n}' is already taken")
            for tag, (v, types) in enumerate(variants):
                if v in PRIM or v in RESERVED or v in s.fns or v in s.structs or v in s.enums or v in s.variants:
                    raise Err(line, f"'{v}' is already taken")
                if n in types: raise Err(line, f"'{v}': an enum can hold itself only through a list, as in  {v}([{n}])")
                s.variants[v] = (n, tag, types)
        for n, (names, variants, line) in s.enum_templates.items():
            taken = lambda x: x in PRIM or x in RESERVED or x in s.fns or x in s.structs or x in s.templates or dict.__contains__(s.enums, x) or x in s.enum_templates
            if n in PRIM or n in RESERVED or n in s.fns or n in s.structs or n in s.templates or n in s.variants: raise Err(line, f"'{n}' is already taken")
            for t in names:
                if taken(t): raise Err(line, f"'{t}' is already taken: name the type parameter differently")
            for tag, (v, types) in enumerate(variants):
                if taken(v) or v in s.variants: raise Err(line, f"'{v}' is already taken")
                s.variants[v] = (n, tag, types)
        std |= s.prelude()
        for n, (variants, line) in declared.items():   # after prelude(), so that Option[Color] is known
            for v, types in variants:
                if any(t not in PRIM and t not in s.structs and t not in s.enums and not is_list(t) for t in types):
                    raise Err(line, f"'{v}': a variant can only hold int, float, bool, str, a struct, an enum or a list")
        for n, (_, _, line) in s.consts.items():
            if n in PRIM or n in RESERVED or n in s.fns or n in s.structs or n in s.enums or n in s.variants:
                raise Err(line, f"'{n}' is already taken")
        for n, (_, line) in declared.items(): s.ctype(n, line)
        if 'FileRead' in std:
            t = s.done['FileRead']
            s.types.append(f'''static inline {t} ox_try_read_file(ox_str path, int l) {{
    ox_str text = {{"", 0, 0}};
    const char *why = ox_try_load(path, &text, l);
    if (why) return ({t}){{ .tag = 1, .u.v_FileError = {{ {{why, (int64_t)strlen(why), 0}} }} }};
    return ({t}){{ .tag = 0, .u.v_FileText = {{ text }} }};
}}''')
        if 'FileWrite' in std:
            t = s.done['FileWrite']
            s.types.append(f'''static inline {t} ox_try_write_file(ox_str path, ox_str text, int l) {{
    const char *why = ox_try_save(path, text, l);
    if (why) return ({t}){{ .tag = 1, .u.v_WriteError = {{ {{why, (int64_t)strlen(why), 0}} }} }};
    return ({t}){{ .tag = 0 }};
}}''')
        for n, (_, _, line) in s.handles.items():
            if n in PRIM or n in RESERVED or n in s.fns or n in s.structs or n in s.enums or n in s.variants or n in s.consts or n in s.templates: raise Err(line, f"'{n}' is already taken")
        for n, (names, fields, line) in s.templates.items():
            if n in PRIM or n in RESERVED or n in s.fns or n in s.enums or n in s.variants or n in s.consts: raise Err(line, f"'{n}' is already taken")
            for t in names:
                if t in PRIM or t in RESERVED or t in s.fns or t in s.structs or t in s.enums or t in s.templates: raise Err(line, f"'{t}' is already taken: name the type parameter differently")
        for n, (_, line) in list(s.structs.items()):
            if n in PRIM or n in RESERVED or n in s.fns: raise Err(line, f"'{n}' is already taken")
            s.ctype(n, line)
        for n, (_, _, _, line) in s.fns.items():
            if n in RESERVED: raise Err(line, f"'{n}' is a built-in")
        everything = s.everything = s.fns, s.structs, s.enums, s.variants, s.consts
        s.queue = [(n, s.prototype(n), None, []) for n in s.fns if n not in s.generics and 'lambda$' not in n]
        if not testing:
            if 'main' not in s.fns and not s.checking: raise Err(1, "missing fn main()")
            if 'main' in s.fns and (s.fns['main'][0] or s.fns['main'][1] or 'main' in s.generics): raise Err(s.fns['main'][3], "main takes nothing and returns nothing")
        s.tests = [n for n in s.fns if testing and n.startswith('test_')]
        for n in s.tests:
            if s.fns[n][0] or s.fns[n][1] or n in s.generics: raise Err(s.fns[n][3], f"'{n}' is a test, so it takes nothing and returns nothing")
        if testing and not s.tests: raise Err(1, "no tests found: a test is a function such as  fn test_add() { assert(1 + 1 == 2) }")
        seen_sizes = imported = None
        protos, at, errors = [], 0, {}   # errors: (line, message) -> Err, the first of each function
        while at < len(s.queue) and len(errors) < MAX_ERRORS:   # copies of generic functions join the end as calls ask for them
            n, proto, context, types = s.queue[at]; at += 1; protos.append(proto)
            params, ret, body, line = everything[0][n]
            s.ret, s.scopes = ret, [{}]
            s.outer, s.caps, s.frame = None, {}, -at   # a new frame for each function
            s.loops, s.par, s.unpacking, s.items, s.reading, s.borrows, s.parts = 0, None, None, {}, {}, {}, {}   # an error may have left these set
            s.fns, s.structs, s.enums, s.variants, s.consts = everything
            s.prefix = n[:n.index('.') + 1] if '.' in n else ''
            if '.' in n:
                # what imported files can see, rebuilt only when something was added: once per function would be slow in a big program
                sizes = tuple(len(d) for d in everything[:4])
                if sizes != seen_sizes:
                    seen_sizes = sizes
                    imported = ({k: v for k, v in s.fns.items() if '.' in k}, Structs({k: v for k, v in s.structs.items() if '.' in k or isinstance(k, Several)}, s.templates), Enums({k: v for k, v in s.enums.items() if '.' in k or k in std}, s.enum_templates), {k: v for k, v in s.variants.items() if '.' in k or k in std})
                s.fns, s.structs, s.enums, s.variants = imported
                s.consts = s.views[n.split('.')[0]]
            try:
                for i, (p, t) in enumerate(params):
                    if isinstance(t, Func):
                        if i in s.var_params[n]: raise Err(line, f"'{p}': a function parameter cannot be 'var'")
                        if s.prefix + p in s.fns or p in BUILTINS or p in MORE_BUILTINS: raise Err(line, f"'{p}' is already a function: give the parameter another name")
                    s.declare(p, t, i in s.var_params[n], line, i in s.var_params[n] or s.byref(t, line))
                if types:   # an imported file's copy also has to see the caller's types it was made for
                    need = set(types).union(*(s.inside(t) for t in types))
                    s.structs = Structs({**s.structs, **{k: v for k, v in everything[1].items() if k in need}}, s.templates)
                    found = {k: v for k, v in everything[2].items() if k in need}
                    s.enums = Enums({**s.enums, **found}, s.enum_templates)
                    s.variants = {**s.variants, **{v: everything[3][v] for vs, _ in found.values() for v, _ in vs}}
                if body and body[0][0] == 'extern':
                    s.extern(proto, params, ret, body[0])
                    continue
                s.at = line; s.mark(line)
                s.emit(proto + " {")
                s.traced = s.trace and not n.startswith('$.')
                if s.traced: s.emit(f'OX_CALL("{n.split("$")[0]}", {int(line)});')
                s.block(body)
                if ret is not None:
                    if not returns(body, {n for n in ('exit', 'panic') if s.builtin(n)}):
                        hint = ": to return the last value, write 'return' before it" if body and body[-1][0] == 'expr' else ''
                        raise Err(line, f"'{n}' does not return a value on every path" + hint)
                    s.emit("ox_die(\"unreachable\", 0);")
                s.emit("}")
                s.at = 0; s.mark(0); s.traced = False
            except Err as x:
                errors.setdefault((x.line, x.msg), Err(x.line, f"{x.msg} ({context})") if context else x)
                s.done = {t: c for t, c in s.done.items() if c is not None}   # types cut off halfway
            except Exception:
                if not errors: raise
                break   # what an earlier error left behind: report that one
        if errors: raise Errors(sorted(errors.values(), key=lambda x: x.line))
        s.fns, s.structs, s.enums, s.variants, s.consts = everything
        runtime = RUNTIME
        if s.ui: runtime = '#define OX_UI\n' + RUNTIME + UI_RUNTIME
        if s.fs: runtime += FS_RUNTIME   # dirent.h only when a program asks about files
        if s.proc: runtime += PROC_RUNTIME
        c_code = [*(['/* ox extern */'] if s.includes else []), *(f'/* ox link {l} */' for l in s.libs), *(f'#include "{h}"' if os.path.isfile(os.path.join(s.folder, h)) else f'#include <{h}>' for h in s.includes)]
        run = "fn_main();"
        if testing: run = "switch (argc > 1 ? atoi(argv[1]) : -1) { " + " ".join(f"case {i}: fn_{n}(); break;" for i, n in enumerate(s.tests)) + " default: return 2; }"
        code = '\n'.join([runtime, *c_code, *s.types, *(p + ';' for p in protos + s.protos), *s.thunks.values(), *s.out, *s.bodies,
                          "int main(int argc, char **argv) { ox_argc = argc; ox_argv = argv; ox_guard(); " + ("ox_seed_init(); " if any(is_map(t) for t in s.done) else "") + run + " return 0; }", ''])
        return s.debug_lines(code) if s.debug else code

def qualify(node, prefix, local, kind):
    """Inside an imported file, its own functions and structs get the file's name in front. kind does the same for a type."""
    if isinstance(node, list): return [qualify(x, prefix, local, kind) for x in node]
    if not isinstance(node, tuple): return node
    if len(node) == 4 and node[0] == 'call' and node[2] in local[0]: node = ('call', node[1], type(node[2])(prefix + node[2]), node[3])
    if len(node) == 4 and node[0] == 'call' and node[2] == 'sort_by' and len(node[3]) == 2 and node[3][1][0] == 'var' and node[3][1][2] in local[0]:
        node = (*node[:3], [node[3][0], ('var', node[3][1][1], prefix + node[3][1][2])])
    if len(node) == 3 and node[0] == 'var' and node[2] in local[1]: return ('var', node[1], prefix + node[2])
    if len(node) == 4 and node[0] in ('match', 'pick'):
        def named(v):
            if isinstance(v, str): return prefix + v if v in local[0] else v
            if v is None: return v
            return ('values', [('var', x[1], prefix + x[2]) if x[0] == 'var' and x[2] in local[0] else qualify(x, prefix, local, kind) for x in v[1]])
        arms = [(l, named(v), binds, qualify(body, prefix, local, kind)) for l, v, binds, body in node[3]]
        return (node[0], node[1], qualify(node[2], prefix, local, kind), arms)
    if len(node) == 6 and node[0] == 'let':
        return (*node[:4], kind(node[4], node[1]), qualify(node[5], prefix, local, kind))
    return tuple(qualify(x, prefix, local, kind) for x in node)

# Built-in functions written in Oxygen. Each is added only to a program that calls it and has nothing of that name.
# A program's own functions come first: these are kept under '$.' names, and imported files see them too.
# The ox_ and Ox names keep their variables apart from the program's own constants and types.
HELPERS = {
    'base_name': '''fn base_name(ox_p: str) -> str {
    var ox_i = len(ox_p)
    while ox_i > 0 and ox_p[ox_i - 1] != 47 and ox_p[ox_i - 1] != 92 { ox_i -= 1 }
    return ox_p[ox_i..]
}''',
    'dir_name': '''fn dir_name(ox_p: str) -> str {
    var ox_i = len(ox_p)
    while ox_i > 0 and ox_p[ox_i - 1] != 47 and ox_p[ox_i - 1] != 92 { ox_i -= 1 }
    if ox_i > 1 { ox_i -= 1 }
    return ox_p[..ox_i]
}''',
    'extension': '''fn extension(ox_p: str) -> str {
    var ox_i = len(ox_p) - 1
    while ox_i > 0 and ox_p[ox_i] != 47 and ox_p[ox_i] != 92 {
        if ox_p[ox_i] == 46 {
            if ox_p[ox_i - 1] == 47 or ox_p[ox_i - 1] == 92 { return "" }
            return ox_p[ox_i..]
        }
        ox_i -= 1
    }
    return ""
}''',
    'join_path': '''fn join_path(ox_a: str, ox_b: str) -> str {
    if len(ox_a) == 0 { return ox_b }
    if len(ox_b) > 0 and ox_b[0] == 47 { return ox_b }
    if ox_a[len(ox_a) - 1] == 47 { return ox_a + ox_b }
    return ox_a + "/" + ox_b
}''',
    'map': '''fn map[OxT, OxU](ox_xs: [OxT], ox_f: fn(OxT) -> OxU) -> [OxU] {
    var ox_out: [OxU] = []
    for ox_x in ox_xs { ox_out.push(ox_f(ox_x)) }
    return ox_out
}''',
    'filter': '''fn filter[OxT](ox_xs: [OxT], ox_f: fn(OxT) -> bool) -> [OxT] {
    var ox_out: [OxT] = []
    for ox_x in ox_xs { if ox_f(ox_x) { ox_out.push(ox_x) } }
    return ox_out
}''',
    'any': '''fn any[OxT](ox_xs: [OxT], ox_f: fn(OxT) -> bool) -> bool {
    for ox_x in ox_xs { if ox_f(ox_x) { return true } }
    return false
}''',
    'all': '''fn all[OxT](ox_xs: [OxT], ox_f: fn(OxT) -> bool) -> bool {
    for ox_x in ox_xs { if not ox_f(ox_x) { return false } }
    return true
}''',
    'count': '''fn count[OxT](ox_xs: [OxT], ox_f: fn(OxT) -> bool) -> int {
    var ox_n = 0
    for ox_x in ox_xs { if ox_f(ox_x) { ox_n += 1 } }
    return ox_n
}''',
    'min_by': '''fn min_by[OxT, OxK](ox_xs: [OxT], ox_f: fn(OxT) -> OxK) -> OxT {
    assert(len(ox_xs) > 0, "min_by() of an empty list")
    var ox_best = 0
    var ox_key = ox_f(ox_xs[0])
    for ox_i in 1..len(ox_xs) {
        let ox_k = ox_f(ox_xs[ox_i])
        if ox_k < ox_key {
            ox_key = ox_k
            ox_best = ox_i
        }
    }
    return copy(ox_xs[ox_best])
}''',
    'max_by': '''fn max_by[OxT, OxK](ox_xs: [OxT], ox_f: fn(OxT) -> OxK) -> OxT {
    assert(len(ox_xs) > 0, "max_by() of an empty list")
    var ox_best = 0
    var ox_key = ox_f(ox_xs[0])
    for ox_i in 1..len(ox_xs) {
        let ox_k = ox_f(ox_xs[ox_i])
        if ox_k > ox_key {
            ox_key = ox_k
            ox_best = ox_i
        }
    }
    return copy(ox_xs[ox_best])
}''',
    'chars': '''fn chars(ox_s: str) -> [str] {
    var ox_out: [str] = []
    for ox_c in ox_s { ox_out.push(ox_c) }
    return ox_out
}''',
    'sorted': '''fn sorted[OxT](ox_xs: [OxT]) -> [OxT] {
    var ox_out = copy(ox_xs)
    sort(ox_out)
    return ox_out
}''',
    'reversed': '''fn reversed[OxT](ox_xs: [OxT]) -> [OxT] {
    var ox_out = copy(ox_xs)
    reverse(ox_out)
    return ox_out
}''',
    'lines': '''fn lines(ox_s: str) -> [str] {
    var ox_out: [str] = []
    var ox_start = 0
    let ox_len = len(ox_s)
    for ox_i in 0..ox_len {
        if ox_s[ox_i] != 10 { continue }
        let ox_end = if ox_i > ox_start and ox_s[ox_i - 1] == 13 { ox_i - 1 } else { ox_i }
        ox_out.push(ox_s[ox_start..ox_end])
        ox_start = ox_i + 1
    }
    if ox_start < ox_len { ox_out.push(ox_s[ox_start..ox_len]) }
    return ox_out
}''',
    'clamp': '''fn clamp[OxT](ox_x: OxT, ox_lo: OxT, ox_hi: OxT) -> OxT {
    if ox_x < ox_lo { return ox_lo }
    if ox_x > ox_hi { return ox_hi }
    return ox_x
}''',
    'repeat': '''fn repeat(ox_s: str, ox_n: int) -> str {
    var ox_out = ""
    for ox_i in 0..ox_n { ox_out += ox_s }
    return ox_out
}''',
}

# Helpers a program cannot call by name: a built-in picks one by the type of its value.
INNER_HELPERS = {
    'count_value': '''fn count_value[OxT](ox_xs: [OxT], ox_v: OxT) -> int {
    var ox_n = 0
    for ox_x in ox_xs { if ox_x == ox_v { ox_n += 1 } }
    return ox_n
}''',
    'count_str': '''fn count_str(ox_s: str, ox_part: str) -> int {
    assert(len(ox_part) > 0, "count() needs text to look for")
    var ox_n = 0
    var ox_at = 0
    while true {
        let ox_i = find(ox_s[ox_at..len(ox_s)], ox_part)
        if ox_i < 0 { break }
        ox_n += 1
        ox_at += ox_i + len(ox_part)
    }
    return ox_n
}''',
}

# Modules that come with Oxygen, written in Oxygen. A file of the same name next to the program is used instead.
MODULES = {'json': r'''// JSON reading and writing:  import "json"
enum Json { JNull, JBool(bool), JInt(int), JNum(float), JStr(str), JList([Json]), JObject([Field]) }
struct Field { key: str, value: Json }
struct Reader { text: str, at: int, error: str }

// The value and "", or JNull and what is wrong.
fn parse(text: str) -> (Json, str) {
    var r = Reader(text, 0, "")
    let v = value(r, 0)
    space(r)
    if r.error == "" and r.at < len(text) { fail(r, "text after the value") }
    if r.error != "" { return JNull, r.error }
    return v, ""
}

fn fail(var r: Reader, why: str) {
    if r.error != "" { return }
    var line = 1
    for i in 0..min(r.at, len(r.text)) { if r.text[i] == 10 { line += 1 } }
    r.error = f"{why} on line {line}"
}

fn peek(r: Reader) -> int { return if r.at < len(r.text) { r.text[r.at] } else { -1 } }

fn space(var r: Reader) {
    while r.at < len(r.text) {
        let c = r.text[r.at]
        if c != 32 and c != 9 and c != 10 and c != 13 { return }
        r.at += 1
    }
}

fn take(var r: Reader, c: int) -> bool {
    space(r)
    if peek(r) != c { return false }
    r.at += 1
    return true
}

fn value(var r: Reader, depth: int) -> Json {
    space(r)
    let c = peek(r)
    if (c == 91 or c == 123) and depth >= 500 {
        fail(r, "nested too deeply")
        return JNull
    }
    if c == 34 { return JStr(string(r)) }
    if c == 91 {
        r.at += 1
        var items: [Json] = []
        if take(r, 93) { return JList(items) }
        while r.error == "" {
            items.push(value(r, depth + 1))
            if take(r, 93) { break }
            if not take(r, 44) { fail(r, "expected ',' or ']'") }
        }
        return JList(items)
    }
    if c == 123 {
        r.at += 1
        var fields: [Field] = []
        if take(r, 125) { return JObject(fields) }
        while r.error == "" {
            space(r)
            if peek(r) != 34 {
                fail(r, "expected a key in quotes")
                break
            }
            let key = string(r)
            if not take(r, 58) { fail(r, "expected ':'") }
            fields.push(Field(key, value(r, depth + 1)))
            if take(r, 125) { break }
            if not take(r, 44) { fail(r, "expected ',' or '}'") }
        }
        return JObject(fields)
    }
    if word(r, "null") { return JNull }
    if word(r, "true") { return JBool(true) }
    if word(r, "false") { return JBool(false) }
    return number(r)
}

fn word(var r: Reader, w: str) -> bool {
    let end = r.at + len(w)
    if end > len(r.text) or r.text[r.at..end] != w { return false }
    r.at = end
    return true
}

fn digits(var r: Reader) -> int {
    let start = r.at
    while peek(r) >= 48 and peek(r) <= 57 { r.at += 1 }
    return r.at - start
}

fn number(var r: Reader) -> Json {
    let start = r.at
    if peek(r) == 45 { r.at += 1 }
    let first = peek(r)
    let whole = digits(r)
    var ok = whole > 0 and (first != 48 or whole == 1)
    var exact = true
    if ok and peek(r) == 46 {
        r.at += 1
        exact = false
        ok = digits(r) > 0
    }
    if ok and (peek(r) == 101 or peek(r) == 69) {
        r.at += 1
        exact = false
        if peek(r) == 43 or peek(r) == 45 { r.at += 1 }
        ok = digits(r) > 0
    }
    let s = r.text[start..r.at]
    if ok and exact and is_int(s) { return JInt(int(s)) }
    if ok and is_float(s) { return JNum(float(s)) }
    fail(r, if ok { "number too large" } else { "expected a value" })
    return JNull
}

fn hex4(var r: Reader) -> int {
    var n = 0
    for i in 0..4 {
        let c = peek(r)
        var d = -1
        if c >= 48 and c <= 57 { d = c - 48 }
        if c >= 97 and c <= 102 { d = c - 87 }
        if c >= 65 and c <= 70 { d = c - 55 }
        if d < 0 {
            fail(r, "\\u needs 4 hex digits")
            return 0
        }
        n = n * 16 + d
        r.at += 1
    }
    return n
}

fn utf8(n: int) -> str {
    if n < 128 { return chr(n) }
    if n < 2048 { return chr(192 + n / 64) + chr(128 + n % 64) }
    if n < 65536 { return chr(224 + n / 4096) + chr(128 + n / 64 % 64) + chr(128 + n % 64) }
    return chr(240 + n / 262144) + chr(128 + n / 4096 % 64) + chr(128 + n / 64 % 64) + chr(128 + n % 64)
}

fn escape(var r: Reader) -> str {
    let c = peek(r)
    r.at += 1
    if c == 34 { return "\"" }
    if c == 92 { return "\\" }
    if c == 47 { return "/" }
    if c == 110 { return "\n" }
    if c == 116 { return "\t" }
    if c == 114 { return "\r" }
    if c == 98 { return chr(8) }
    if c == 102 { return chr(12) }
    if c != 117 {
        fail(r, "unknown escape")
        return ""
    }
    var n = hex4(r)
    if n >= 55296 and n < 56320 and word(r, "\\u") {
        let low = hex4(r)
        if low >= 56320 and low < 57344 { return utf8(65536 + (n - 55296) * 1024 + low - 56320) }
        fail(r, "half of a surrogate pair")
    }
    if n >= 55296 and n < 57344 { fail(r, "half of a surrogate pair") }
    return utf8(n)
}

fn string(var r: Reader) -> str {
    r.at += 1
    var out = ""
    var start = r.at
    while r.at < len(r.text) {
        let c = r.text[r.at]
        if c == 34 {
            out += r.text[start..r.at]
            r.at += 1
            return out
        }
        if c < 32 {
            fail(r, "line break or control character in a str")
            return out
        }
        r.at += 1
        if c == 92 {
            out += r.text[start..r.at - 1]
            out += escape(r)
            start = r.at
        }
    }
    fail(r, "str is never closed")
    return out
}

// The value as JSON text, with no spaces.
fn encode(v: Json) -> str {
    var out = ""
    add_value(v, out)
    return out
}

fn add_str(s: str, var out: str) {
    out += "\""
    var start = 0
    for i in 0..len(s) {
        let c = s[i]
        if c >= 32 and c != 34 and c != 92 { continue }
        out += s[start..i]
        start = i + 1
        if c == 34 { out += "\\\"" }
        else if c == 92 { out += "\\\\" }
        else if c == 10 { out += "\\n" }
        else if c == 9 { out += "\\t" }
        else if c == 13 { out += "\\r" }
        else {
            out += if c < 16 { "\\u000" } else { "\\u001" }
            out += "0123456789abcdef"[c % 16..c % 16 + 1]
        }
    }
    out += s[start..len(s)]
    out += "\""
}

fn add_value(v: Json, var out: str) {
    match v {
        JNull { out += "null" }
        JBool(b) { out += str(b) }
        JInt(n) { out += str(n) }
        JNum(x) {
            if x - x != 0.0 { out += "null" }
            else {
                let s = str(x)
                out += s
                if "." not in s and "e" not in s { out += ".0" }
            }
        }
        JStr(s) { add_str(s, out) }
        JList(items) {
            out += "["
            for i, item in items {
                if i > 0 { out += "," }
                add_value(item, out)
            }
            out += "]"
        }
        JObject(fields) {
            out += "{"
            for i, f in fields {
                if i > 0 { out += "," }
                add_str(f.key, out)
                out += ":"
                add_value(f.value, out)
            }
            out += "}"
        }
    }
}

// The member of an object, copied; JNull when it is missing. The last of two equal keys wins.
fn get(v: Json, key: str) -> Json {
    match v {
        JObject(fields) {
            for i in 0..len(fields) {
                if fields[len(fields) - 1 - i].key == key { return copy(fields[len(fields) - 1 - i].value) }
            }
        }
        else { }
    }
    return JNull
}

// One member of an object by key, or the fallback when it is missing or another kind. Nothing is copied but a str.
fn get_str(v: Json, key: str, fallback: str) -> str {
    match v {
        JObject(fields) {
            for i in 0..len(fields) {
                if fields[len(fields) - 1 - i].key == key {
                    match fields[len(fields) - 1 - i].value {
                        JStr(s) { return s }
                        else { return fallback }
                    }
                }
            }
        }
        else { }
    }
    return fallback
}

fn get_int(v: Json, key: str, fallback: int) -> int {
    match v {
        JObject(fields) {
            for i in 0..len(fields) {
                if fields[len(fields) - 1 - i].key == key {
                    match fields[len(fields) - 1 - i].value {
                        JInt(n) { return n }
                        else { return fallback }
                    }
                }
            }
        }
        else { }
    }
    return fallback
}

fn get_num(v: Json, key: str, fallback: float) -> float {
    match v {
        JObject(fields) {
            for i in 0..len(fields) {
                if fields[len(fields) - 1 - i].key == key {
                    match fields[len(fields) - 1 - i].value {
                        JInt(n) { return float(n) }
                        JNum(x) { return x }
                        else { return fallback }
                    }
                }
            }
        }
        else { }
    }
    return fallback
}

fn get_bool(v: Json, key: str, fallback: bool) -> bool {
    match v {
        JObject(fields) {
            for i in 0..len(fields) {
                if fields[len(fields) - 1 - i].key == key {
                    match fields[len(fields) - 1 - i].value {
                        JBool(b) { return b }
                        else { return fallback }
                    }
                }
            }
        }
        else { }
    }
    return fallback
}

// The items of a list, copied; empty for anything else.
fn items(v: Json) -> [Json] {
    match v {
        JList(found) { return copy(found) }
        else { }
    }
    var none: [Json] = []
    return none
}
'''}

def load(path, files, unsaved={}):
    """Parses the program at path and every file it imports, each once. files collects (path, source) by file number."""
    fns, var_params, exports, views, types, enums, generics, templates, handles = {}, {}, {}, {}, {}, {}, {}, {}, {}
    enum_templates = {}
    folder = os.path.dirname(path)
    main_name = os.path.splitext(os.path.basename(path))[0]
    root = oxypkg.find_root(folder)
    packages = os.path.join(root, oxypkg.FOLDER) if root else None
    where = {}   # module name -> the file it was read from
    def find(name, near):
        """The file that  import "name"  means in a file of the folder near: its neighbour, else a package.
        "folder/name" is looked for beside the importing file, then from the folder of the main file."""
        other = (near + '/' if near else '') + name + '.og'
        if os.path.isfile(other): return other
        if '/' in name:
            other = (folder + '/' if folder else '') + name + '.og'
            return other if os.path.isfile(other) else None
        if root and name in oxypkg.read(root)['lock']:   # only what oxy.json lists, never a stray folder
            other = os.path.join(packages, name, name + '.og')
            if os.path.isfile(other): return other
    def parse(file, module, loading, src=None, near=folder):
        if src is None: src = unsaved.get(os.path.realpath(file))   # text an editor has not saved yet
        if src is None:
            with open(file, encoding='utf-8-sig') as f:
                try: src = f.read()
                except UnicodeDecodeError: sys.exit(f"oxy: {file}: not a UTF-8 text file")
        files.append((file, src))
        def imported(spec, line):
            """The constants of an imported file, loading it the first time."""
            name = spec.rsplit('/', 1)[-1]
            if name == (module or main_name): raise Err(line, "a file cannot import itself")
            if name in loading: raise Err(line, f"'{name}' and '{module or main_name}' import each other")
            other = find(spec, near)
            if name in exports:
                if other and (name not in where or not os.path.samefile(other, where[name])):
                    raise Err(line, f"two files are imported as '{name}': {where.get(name, 'the built-in module')} and {other}; rename one")
            elif other:
                where[name] = other
                exports[name] = parse(other, name, loading | {name}, near=os.path.dirname(other))
            elif spec in MODULES: exports[name] = parse(name + '.og', name, loading | {name}, MODULES[name])
            else:
                listed = root and spec in oxypkg.read(root)['lock']
                raise Err(line, f"cannot import '{spec}': " + (f"the package is not installed: run  oxy install" if listed else
                          f"there is no {spec}.og next to this file or the main file" if '/' in spec else
                          f"there is no {spec}.og next to this file (for a package, first: oxy add <git url>)"))
            return exports[name]
        parser = Parser(lex(src, (len(files) - 1) * SPAN + 1), imported)
        structs, own = parser.program()
        if module is None:
            enum_templates.update(parser.enum_templates)
            fns.update(own); var_params.update(parser.var_params)
            return {**structs, **types}, parser
        open_types = set()   # the type parameters of the function being renamed
        for name, (header, spelled, line) in parser.handles.items():
            if name in PRIM or name in RESERVED or name in own or name in parser.templates: raise Err(line, f"'{name}' is already taken")
            handles[f"{module}.{name}"] = (header, spelled, line)
        def kind(t, line):
            """A type written in this file, with its own structs renamed. The main file's types are out of sight."""
            if t is None: return None
            if isinstance(t, Several): return Several([kind(x, line) for x in t.items])
            if is_set(t): return Set(kind(t.key, line))
            if is_map(t): return Map(kind(t.key, line), kind(t.val, line))
            if isinstance(t, Func): return type(t)([kind(x, line) for x in t.args], kind(t.ret, line))
            if isinstance(t, tuple): return (t[0], kind(t[1], line), *t[2:])
            if t in open_types: return t
            if t in parser.handles: return f"{module}.{t}"
            if isinstance(t, App):
                return App(f"{module}.{t.base}" if t.base in parser.templates or t.base in parser.enum_templates else t.base, [kind(x, line) for x in t.args])
            if t in structs or t in parser.enums: return f"{module}.{t}"
            if t in PRIM or '.' in t or t in ('FileRead', 'FileWrite'): return t
            use = type_hint(t)
            raise Err(line, f"unknown type '{t}'" + (f": use '{use}'" if use else ''))
        for name, (fields, line) in structs.items():
            if name in PRIM or name in RESERVED or name in parser.consts: raise Err(line, f"'{name}' is already taken")
            types[f"{module}.{name}"] = (Fields((f, kind(t, line)) for f, t in fields), line)
        for name, (names, fields, line) in parser.templates.items():
            if name in PRIM or name in RESERVED or name in parser.consts or name in own: raise Err(line, f"'{name}' is already taken")
            open_types.clear(); open_types.update(names)
            templates[f"{module}.{name}"] = (names, Fields((f, kind(t, line)) for f, t in fields), line)
        open_types.clear()
        variants, unit = [], set()
        for name, (found, line) in parser.enums.items():
            for n in (name, *(v for v, _ in found)):
                if n in PRIM or n in RESERVED or n in parser.consts or n in own or n in structs: raise Err(line, f"'{n}' is already taken")
            variants += [v for v, _ in found]
            unit.update(v for v, payload in found if not payload)
            enums[f"{module}.{name}"] = ([(f"{module}.{v}", [kind(t, line) for t in payload]) for v, payload in found], line)
        for name, (names, found, line) in parser.enum_templates.items():
            for n in (name, *(v for v, _ in found)):
                if n in PRIM or n in RESERVED or n in parser.consts or n in own or n in structs: raise Err(line, f"'{n}' is already taken")
            variants += [v for v, _ in found]
            unit.update(v for v, payload in found if not payload)
            open_types.clear(); open_types.update(names)
            enum_templates[f"{module}.{name}"] = (names, [(f"{module}.{v}", [kind(t, line) for t in payload]) for v, payload in found], line)
        open_types.clear()
        local = {*own, *structs, *parser.templates, *variants}, unit
        public = {n: c for n, c in parser.consts.items() if '.' not in n}
        def moved(e):
            """A field's default, with this file's names written as the importing file knows them."""
            if e[0] == 'var' and e[2] in public: return ('var', e[1], f"{module}.{e[2]}")
            if e[0] == 'call': return (*qualify(e, module + '.', local, kind)[:3], [moved(x) for x in e[3]])
            return qualify(e, module + '.', local, kind)
        for name, fields in [*((n, f) for n, (f, _) in structs.items()), *((n, f) for n, (_, f, _) in parser.templates.items())]:
            made = types[f"{module}.{name}"][0] if name in structs else templates[f"{module}.{name}"][1]
            made.defaults = {f: moved(e) for f, e in fields.defaults.items()}
        for name, (_, _, line) in public.items():
            if name in PRIM or name in RESERVED or name in own: raise Err(line, f"'{name}' is already taken")
        for name, (params, ret, body, line) in own.items():
            if name in RESERVED: raise Err(line, f"'{name}' is a built-in")
            open_types.clear(); open_types.update(parser.generics.get(name, []))
            if open_types: generics[f"{module}.{name}"] = parser.generics[name]
            fns[f"{module}.{name}"] = ([(p, kind(t, line)) for p, t in params], kind(ret, line), qualify(body, module + '.', local, kind), line)
            var_params[f"{module}.{name}"] = parser.var_params[name]
        views[module] = parser.consts   # what the functions of this file can see
        return public, variants
    structs, parser = parse(path, None, {main_name})
    used = {c for _, _, body, _ in fns.values() for c in called(body)}
    for name, source in {**HELPERS, **INNER_HELPERS}.items():
        if name not in used and not (name in INNER_HELPERS and 'count' in used): continue
        files.append(('<built-in>', source))
        helper = Parser(lex(source, (len(files) - 1) * SPAN + 1))
        _, found = helper.program()
        fns['$.' + name], var_params['$.' + name], views['$'] = found[name], helper.var_params[name], {}
        if name in helper.generics: generics['$.' + name] = helper.generics[name]
    return structs, fns, var_params, {**parser.enums, **enums}, parser.consts, views, {**parser.generics, **generics}, {**parser.templates, **templates}, {**parser.handles, **handles}, enum_templates

def indexed(e):
    """True if e reaches into an array or list, like a[i] or a[i].f"""
    while e[0] == 'field': e = e[2]
    return e[0] == 'index'

def breaks(body):
    """True if a 'break' in body leaves the loop around it. Inner loops keep their own."""
    return any(st[0] == 'break' or (st[0] == 'if' and (breaks(st[3]) or breaks(st[4])))
               or (st[0] == 'match' and any(breaks(arm[3]) for arm in st[3])) for st in body)

# built-ins that use the screen, the keyboard or shared state, so threads cannot call them
SERIAL = {'print','write','key','sleep','random','clear','home','input','eof','write_file','try_write_file','append_file','make_dir','remove_file','rename_file','run','exit','eprint', *UI}

def key_name(e):
    """The function named by sort_by's second value, written f or file.f."""
    if e[0] == 'var': return e[2]
    if e[0] == 'field' and e[2][0] == 'var': return f"{e[2][2]}.{e[3]}"

def called(node, pure=lambda node: False):
    """Names of everything called anywhere inside an AST node, leaving out the calls that pure() accepts."""
    todo = [node] if isinstance(node, (tuple, list)) else []   # a loop: much quicker than a generator inside a generator
    while todo:
        node = todo.pop()
        if isinstance(node, tuple) and node and node[0] == 'call':
            if not pure(node): yield node[2]
            if node[2] == 'sort_by' and len(node[3]) == 2 and key_name(node[3][1]): yield key_name(node[3][1])
        todo.extend(x for x in reversed(node) if isinstance(x, (tuple, list)))

def nodes(tree):
    """Every tuple and list in tree, parents first. A loop, so a very long expression cannot overflow Python's C stack."""
    todo = [tree]
    while todo:
        node = todo.pop()
        if isinstance(node, (tuple, list)):
            yield node
            todo.extend(reversed(node))

def holds_function(body, prefix, fns):
    """True if the code keeps one of the program's functions in a variable:  let op = double"""
    return any(isinstance(n, tuple) and len(n) == 6 and n[0] == 'let' and isinstance(n[5], tuple) and n[5][:1] == ('var',)
               and prefix + n[5][2] in fns for n in nodes(body))

def reads(body, fields):
    """True if the code reads a field with one of these names."""
    if not fields: return False
    return any(isinstance(n, tuple) and len(n) == 4 and (n[0] == 'field' and n[3] in fields
               or n[0] == 'call' and isinstance(n[2], Method) and n[2].rsplit('.', 1)[-1] in fields) for n in nodes(body))

def serial_functions(fns, fn_fields, types):
    """Maps each function that reaches a SERIAL built-in, directly or through calls, to that built-in."""
    def counts_value(n):
        prefix = n[:n.index('.') + 1] if '.' in n else ''
        def pure(c):
            if c[2] == 'clear' and 'clear' not in fns and len(c[3]) == 1: return True   # empties a list; not the terminal
            if c[2] != 'count' or 'count' in fns or len(c[3]) != 2: return False
            what = c[3][1]
            return not (what[0] == 'var' and (what[2] in fns or prefix + what[2] in fns))
        return pure
    calls = {n: list(called(body, counts_value(n))) for n, (_, _, body, _) in fns.items()}
    found, more = {n: 'a function value' for n, (params, _, _, _) in fns.items() if any(isinstance(t, Func) for _, t in params)}, True
    found.update({n: 'a C function' for n, (_, _, body, _) in fns.items() if body and body[0][0] == 'extern'})
    found.update({n: 'a function value' for n, (_, _, body, _) in fns.items() if holds_function(body, n[:n.index('.') + 1] if '.' in n else '', fns)})
    found.update({n: 'a function value' for n, (_, _, body, _) in fns.items() if reads(body, fn_fields)})
    while more:
        more = False
        for n, names in calls.items():
            if n in found: continue
            for c in names:
                if '.' in n and '.' not in c: why = c if c in SERIAL else found.get('$.' + c)   # an imported file sees only built-ins and imports
                else: why = c if c in SERIAL and c not in fns and c not in types else found.get(c if c in fns else '$.' + c)   # write_file may be the program's own
                if not why and isinstance(c, Method) and c not in fns:
                    # x.f() may be f of the file that x's type is from, which is not known yet: any of them could be meant
                    why = next((found[k] for k in list(found) if k.endswith('.' + c) and not k.startswith('$.')), None)
                if why: found[n], more = why, True; break
    return found

def returns(body, exits):
    """True if execution cannot reach the end of body. exits: which of exit() and panic() are the built-in ones."""
    return any(st[0] == 'return' or (st[0] == 'expr' and st[2][0] == 'call' and st[2][2] in exits) or (st[0] == 'if' and returns(st[3], exits) and returns(st[4], exits))
               or (st[0] == 'while' and st[2][0] == 'bool' and st[2][2] == 'true' and not breaks(st[3]))
               or (st[0] == 'match' and all(returns(arm[3], exits) for arm in st[3])) for st in body)

RUNTIME = r'''#pragma GCC diagnostic ignored "-Wunused-function"
#ifndef _WIN32
#define _DEFAULT_SOURCE
#endif
#include <errno.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#include <time.h>
typedef struct { const char *p; int64_t len; int64_t *rc; } ox_str;   /* rc is 0 for literals */
static inline void ox_retain_ox_str(const ox_str *s) { if (s->rc) __atomic_add_fetch(s->rc, 1, __ATOMIC_RELAXED); }
static inline void ox_free_ox_str(ox_str *s) { if (s->rc && !__atomic_sub_fetch(s->rc, 1, __ATOMIC_ACQ_REL)) free(s->rc); }
static inline bool ox_str_eq(ox_str a, ox_str b) { return a.len == b.len && !memcmp(a.p, b.p, (size_t)a.len); }
static inline int ox_str_cmp(ox_str x, ox_str y) {   /* by bytes; a prefix comes first */
    int c = memcmp(x.p, y.p, (size_t)(x.len < y.len ? x.len : y.len));
    return c ? c : (x.len > y.len) - (x.len < y.len);
}
static inline void ox_print(ox_str s) { fwrite(s.p, 1, (size_t)s.len, stdout); }
static inline void ox_quote(ox_str s, FILE *f) {
    fputc('"', f);
    for (int64_t i = 0; i < s.len; i++) {
        char c = s.p[i];
        if (c == '\n') fputs("\\n", f); else if (c == '\t') fputs("\\t", f); else if (c == '\r') fputs("\\r", f);
        else { if (c == '"' || c == '\\') fputc('\\', f); fputc(c, f); }
    }
    fputc('"', f);
}
/* bytes in the UTF-8 character at i; a byte that does not start one counts alone */
static inline int64_t ox_char_len(ox_str s, int64_t i) {
    unsigned char c = (unsigned char)s.p[i];
    int64_t want = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : c >= 0xC0 ? 2 : 1, n = 1;
    while (n < want && i + n < s.len && ((unsigned char)s.p[i + n] & 0xC0) == 0x80) n++;
    return n;
}
/* with --trace, each function keeps its name and the line it is on, and a panic prints the chain */
typedef struct ox_frame { const char *name; int line; struct ox_frame *up; } ox_frame;
static _Thread_local ox_frame *ox_top;
static inline void ox_leave(ox_frame *f) { ox_top = f->up; }
#define OX_CALL(name, line) __attribute__((cleanup(ox_leave))) ox_frame ox_here = {name, line, ox_top}; ox_top = &ox_here
static void ox_print_calls(void) {
    int n = 0;
    for (ox_frame *f = ox_top; f; f = f->up, n++) {
        if (n >= 20) continue;
        const char *how = n ? "called from" : "in";
        if (f->line < 1000000) fprintf(stderr, "  %s %s (line %d)\n", how, f->name, f->line);
        else fprintf(stderr, "  %s %s (%s line %d)\n", how, f->name, ox_files[f->line / 1000000], f->line % 1000000);
    }
    if (n > 20) fprintf(stderr, "  ... and %d more calls\n", n - 20);
}
static _Noreturn void ox_die(const char *m, int l) { static int dying; if (__atomic_exchange_n(&dying, 1, __ATOMIC_SEQ_CST)) for (;;) {} fflush(stdout); if (l < 0) fprintf(stderr, "panic: %s (in a parallel sum)\n", m); else if (l < 1000000) fprintf(stderr, "panic: %s (line %d)\n", m, l); else fprintf(stderr, "panic: %s (%s line %d)\n", m, ox_files[l / 1000000], l % 1000000); ox_print_calls(); fflush(stderr); _Exit(101); }
static _Noreturn void ox_panic(ox_str why, int l) {
    char m[512]; int n = why.len > 400 ? 400 : (int)why.len;
    snprintf(m, sizeof m, "%.*s", n, why.p);
    ox_die(m, l);
}
static _Noreturn void ox_assert_fail(ox_str why, int l) {
    char m[512]; int n = why.len > 400 ? 400 : (int)why.len;
    snprintf(m, sizeof m, "assertion failed%s%.*s", n ? ": " : "", n, why.p);
    ox_die(m, l);
}
#define OX_OP(name, builtin) static inline int64_t name(int64_t a, int64_t b, int l) { int64_t r; if (builtin(a, b, &r)) ox_die("integer overflow", l); return r; }
OX_OP(ox_add, __builtin_add_overflow)
OX_OP(ox_sub, __builtin_sub_overflow)
OX_OP(ox_mul, __builtin_mul_overflow)
#pragma omp declare reduction(oxadd: int64_t: omp_out = ox_add(omp_out, omp_in, -1)) initializer(omp_priv = 0)
static inline int64_t ox_div(int64_t a, int64_t b, int l) { if (b == 0) ox_die("division by zero", l); if ((((uint64_t)a | (uint64_t)b) >> 32) == 0) return (uint32_t)a / (uint32_t)b; if (a == INT64_MIN && b == -1) ox_die("integer overflow", l); return a / b; }
static inline int64_t ox_mod(int64_t a, int64_t b, int l) { if (b == 0) ox_die("division by zero", l); if ((((uint64_t)a | (uint64_t)b) >> 32) == 0) return (uint32_t)a % (uint32_t)b; return b == -1 ? 0 : a % b; }
static inline int64_t ox_pow(int64_t b, int64_t e, int l) {
    if (e < 0) ox_die("negative exponent", l);
    int64_t r = 1;
    while (e) {
        if (e & 1) r = ox_mul(r, b, l);
        if ((e >>= 1)) b = ox_mul(b, b, l);   /* no squaring after the last bit, so it cannot overflow early */
    }
    return r;
}
static _Noreturn void ox_exit(int64_t code, int l) { if (code < 0 || code > 255) ox_die("exit code must be 0 to 255", l); exit((int)code); }
static inline int64_t ox_shl(int64_t a, int64_t b, int l) { if ((uint64_t)b > 63) ox_die("shift out of range", l); return (int64_t)((uint64_t)a << b); }
static inline int64_t ox_shr(int64_t a, int64_t b, int l) { if ((uint64_t)b > 63) ox_die("shift out of range", l); return a >> b; }
static inline void *ox_list_alloc(int64_t n, size_t size, int l) {
    if (n < 0) ox_die("negative list size", l);
    if (!n) return 0;
    void *p = (uint64_t)n > SIZE_MAX / 2 / size ? 0 : malloc((size_t)n * size); if (!p) ox_die("out of memory", l); return p;
}
/* crash messages that say which value was wrong; kept out of line so the checks stay small */
#define OX_COLD static _Noreturn __attribute__((cold, noinline)) void
static void ox_clip(char *out, ox_str s) {   /* "text", cut at 60 bytes on a whole character; control bytes show as ? */
    int64_t n = s.len, j = 0; if (n > 60) { n = 60; while (n && (s.p[n] & 0xC0) == 0x80) n--; }
    out[j++] = '"';
    for (int64_t i = 0; i < n; i++) out[j++] = (unsigned char)s.p[i] < 32 || s.p[i] == 127 ? '?' : s.p[i];
    out[j++] = '"'; if (n < s.len) { memcpy(out + j, "...", 3); j += 3; } out[j] = 0;
}
OX_COLD ox_die_idx(int64_t i, int64_t n, int l) { char m[128]; snprintf(m, sizeof m, "index out of bounds: index %" PRId64 ", length %" PRId64, i, n); ox_die(m, l); }
OX_COLD ox_die_slice(int64_t a, int64_t b, int64_t n, int l) { char m[128]; snprintf(m, sizeof m, "slice out of bounds: [%" PRId64 "..%" PRId64 "], length %" PRId64, a, b, n); ox_die(m, l); }
OX_COLD ox_no_key_int64_t(int64_t k, int l) { char m[64]; snprintf(m, sizeof m, "missing key %" PRId64, k); ox_die(m, l); }
OX_COLD ox_no_key_ox_str(ox_str k, int l) { char q[72], m[96]; ox_clip(q, k); snprintf(m, sizeof m, "missing key %s", q); ox_die(m, l); }
OX_COLD ox_die_text(const char *why, ox_str s, int l) { char q[72], m[128]; ox_clip(q, s); snprintf(m, sizeof m, "%s: %s", why, q); ox_die(m, l); }
static inline int64_t ox_idx(int64_t i, int64_t n, int l) { if ((uint64_t)i >= (uint64_t)n) ox_die_idx(i, n, l); return i; }
static inline ox_str ox_slice(ox_str s, int64_t a, int64_t b, int l) { if (a < 0 || b < a || b > s.len) ox_die_slice(a, b, s.len, l); return (ox_str){s.p + a, b - a, s.rc}; }
static inline ox_str ox_trim(ox_str s) {   /* a slice without spaces, tabs or line ends at either side */
    int64_t a = 0, b = s.len;
    while (a < b && s.p[a] && strchr(" \t\r\n", s.p[a])) a++;
    while (b > a && s.p[b - 1] && strchr(" \t\r\n", s.p[b - 1])) b--;
    return (ox_str){s.p + a, b - a, s.rc};
}
/* a counted string has {references, capacity} in front of its bytes */
static inline ox_str ox_alloc(size_t len, size_t cap, int l) {
    int64_t *rc = cap > SIZE_MAX / 2 ? 0 : malloc(2 * sizeof *rc + cap); if (!rc) ox_die("out of memory", l);
    rc[0] = 1; rc[1] = (int64_t)cap;
    return (ox_str){(char *)(rc + 2), (int64_t)len, rc};
}
static inline ox_str ox_concat(ox_str a, ox_str b, int l) {
    if ((uint64_t)a.len + (uint64_t)b.len > SIZE_MAX / 2) ox_die("out of memory", l);
    size_t n = (size_t)(a.len + b.len); ox_str s = ox_alloc(n, n, l); char *d = (char *)s.p;
    memcpy(d, a.p, (size_t)a.len); memcpy(d + a.len, b.p, (size_t)b.len);
    return s;
}
/* s += b: write in place when s is the only owner and has room, else move to a buffer twice the size */
static inline void ox_append(ox_str *s, ox_str b, int l) {
    if ((uint64_t)s->len + (uint64_t)b.len > SIZE_MAX / 4) ox_die("out of memory", l);
    size_t n = (size_t)(s->len + b.len);
    if (s->rc && __atomic_load_n(s->rc, __ATOMIC_ACQUIRE) == 1 && (size_t)(s->p - (char *)(s->rc + 2)) + n <= (size_t)s->rc[1]) {
        memcpy((char *)s->p + s->len, b.p, (size_t)b.len); s->len = (int64_t)n; return;
    }
    ox_str r = ox_alloc(n, n < 8 ? 16 : 2 * n, l); char *d = (char *)r.p;
    memcpy(d, s->p, (size_t)s->len); memcpy(d + s->len, b.p, (size_t)b.len);
    ox_free_ox_str(s); *s = r;
}
static inline int64_t ox_find(ox_str s, ox_str sub) {   /* byte position of the first match, or -1 */
    if (!sub.len) return 0;
    for (int64_t i = 0; s.len - i >= sub.len; i++) {
        const char *p = memchr(s.p + i, sub.p[0], (size_t)(s.len - i - sub.len + 1));
        if (!p) break;
        i = p - s.p;
        if (!memcmp(p, sub.p, (size_t)sub.len)) return i;
    }
    return -1;
}
static inline ox_str ox_join(const ox_str *v, int64_t n, ox_str sep, int l) {
    uint64_t len = 0;
    for (int64_t i = 0; i < n; i++) {
        len += (uint64_t)v[i].len + (i ? (uint64_t)sep.len : 0);
        if (len > SIZE_MAX / 2) ox_die("out of memory", l);
    }
    ox_str s = ox_alloc((size_t)len, (size_t)len, l); char *at = (char *)s.p;
    for (int64_t i = 0; i < n; i++) {
        if (i) { memcpy(at, sep.p, (size_t)sep.len); at += sep.len; }
        memcpy(at, v[i].p, (size_t)v[i].len); at += v[i].len;
    }
    return s;
}
static inline ox_str ox_replace(ox_str s, ox_str from, ox_str to, int l) {   /* every match, left to right */
    if (!from.len) ox_die("replace() needs text to look for", l);
    uint64_t len = (uint64_t)s.len;
    for (int64_t i = 0, k; (k = ox_find((ox_str){s.p + i, s.len - i, 0}, from)) >= 0; i += k + from.len) {
        len = len - (uint64_t)from.len + (uint64_t)to.len;
        if (len > SIZE_MAX / 2) ox_die("out of memory", l);
    }
    ox_str r = ox_alloc((size_t)len, (size_t)len, l); char *d = (char *)r.p; int64_t i = 0, k;
    while ((k = ox_find((ox_str){s.p + i, s.len - i, 0}, from)) >= 0) {
        memcpy(d, s.p + i, (size_t)k); d += k;
        memcpy(d, to.p, (size_t)to.len); d += to.len;
        i += k + from.len;
    }
    memcpy(d, s.p + i, (size_t)(s.len - i));
    return r;
}
static inline bool ox_starts_with(ox_str s, ox_str p) { return p.len <= s.len && !memcmp(s.p, p.p, (size_t)p.len); }
static inline bool ox_ends_with(ox_str s, ox_str p) { return p.len <= s.len && !memcmp(s.p + s.len - p.len, p.p, (size_t)p.len); }
/* a new str with the 26 ASCII letters from 'first' switched to the other case; other bytes are kept */
static inline ox_str ox_case(ox_str s, char first, int l) {
    ox_str r = ox_alloc((size_t)s.len, (size_t)s.len, l); char *d = (char *)r.p;
    for (int64_t i = 0; i < s.len; i++) d[i] = (unsigned char)(s.p[i] - first) < 26 ? s.p[i] ^ 32 : s.p[i];
    return r;
}
static inline ox_str ox_heap(const char *p, int64_t n) { ox_str s = ox_alloc((size_t)n, (size_t)n, 0); memcpy((char *)s.p, p, (size_t)n); return s; }
static ox_str ox_format_time(int64_t when, ox_str f, int l) {   /* local time; its own %-codes, the same everywhere */
    time_t t = (time_t)when; struct tm v;
#ifdef _WIN32
    if (localtime_s(&v, &t)) ox_die("format_time(): time out of range", l);
#else
    if (!localtime_r(&t, &v)) ox_die("format_time(): time out of range", l);
#endif
    char *b = malloc((size_t)f.len * 8 + 1); size_t n = 0;
    if (!b) ox_die("out of memory", l);
    for (int64_t i = 0; i < f.len; i++) {
        if (f.p[i] != '%') { b[n++] = f.p[i]; continue; }
        char c = ++i < f.len ? f.p[i] : 0;
        long long x = c == 'Y' ? v.tm_year + 1900LL : c == 'm' ? v.tm_mon + 1 : c == 'd' ? v.tm_mday : c == 'H' ? v.tm_hour : c == 'M' ? v.tm_min : c == 'S' ? v.tm_sec : -1;
        if (c == '%') b[n++] = '%';
        else if (x == -1) ox_die("format_time(): a pattern may use %Y %m %d %H %M %S and %%", l);
        else n += (size_t)sprintf(b + n, c == 'Y' ? "%04lld" : "%02lld", x);
    }
    ox_str r = ox_heap(b, (int64_t)n); free(b); return r;
}
static inline char *ox_cstr(ox_str s, int l) {   /* a copy that ends in a zero byte, for C */
    if (s.len && memchr(s.p, 0, (size_t)s.len)) ox_die("a str with a zero byte cannot be passed to C", l);
    char *p = malloc((size_t)s.len + 1); if (!p) ox_die("out of memory", l);
    if (s.len) memcpy(p, s.p, (size_t)s.len);
    p[s.len] = 0; return p;
}
static inline ox_str ox_from_c(const char *p, int l) { if (!p) ox_die("a C function returned NULL", l); return ox_heap(p, (int64_t)strlen(p)); }
static ox_str ox_pad(ox_str v, int64_t width, int left, int zero) {   /* width counts characters, not bytes */
    int64_t chars = 0;
    for (int64_t i = 0; i < v.len; i++) chars += (v.p[i] & 0xC0) != 0x80;
    int64_t fill = chars < width ? width - chars : 0, n = v.len + fill, sign = zero && v.len && v.p[0] == '-';
    ox_str s = ox_alloc((size_t)n, (size_t)n, 0); char *p = (char *)s.p;
    if (left) { memcpy(p, v.p, (size_t)v.len); memset(p + v.len, ' ', (size_t)fill); }
    else { if (sign) p[0] = '-'; memset(p + sign, zero ? '0' : ' ', (size_t)fill); memcpy(p + sign + fill, v.p + sign, (size_t)(v.len - sign)); }
    return s;
}
static inline double ox_show_float(double v) { return isnan(v) ? __builtin_nan("") : v; }
static inline ox_str ox_chr(int64_t v, int l) { if (v < 0 || v > 255) ox_die("chr() needs a byte, 0 to 255", l); char c = (char)v; return ox_heap(&c, 1); }
static inline char *ox_digits_of(int64_t v, char *end) {   /* writes v backwards from end and returns where it starts; much faster than printf */
    uint64_t u = v < 0 ? 0 - (uint64_t)v : (uint64_t)v;
    do *--end = (char)('0' + u % 10); while (u /= 10);
    if (v < 0) *--end = '-';
    return end;
}
static inline ox_str ox_str_int(int64_t v) { char b[24], *p = ox_digits_of(v, b + 24); return ox_heap(p, b + 24 - p); }
static inline void ox_put_int(int64_t v, FILE *f) { char b[24], *p = ox_digits_of(v, b + 24); fwrite(p, 1, (size_t)(b + 24 - p), f); }
/* the fewest digits from 15 to 17 that read back as the same value, so float(str(x)) == x */
static inline int ox_float_text(char b[32], double v) {
    v = ox_show_float(v);
    for (int digits = 15;; digits++) {
        int n = snprintf(b, 32, "%.*g", digits, v);
        if (digits == 17 || isnan(v) || strtod(b, NULL) == v) return n;
    }
}
static inline ox_str ox_str_float(double v) { char b[32]; int n = ox_float_text(b, v); return ox_heap(b, n); }
static inline void ox_put_float(double v, FILE *f) { char b[32]; int n = ox_float_text(b, v); fwrite(b, 1, (size_t)n, f); }
/* the text str() builds for a list, map, struct or enum: the same as print() writes */
typedef struct { char *p; size_t n, cap; } ox_sb;
static inline void ox_sb_add(ox_sb *b, const char *p, size_t n) {
    if (n > b->cap - b->n) {
        size_t cap = b->cap ? b->cap : 64;
        while (n > cap - b->n) { if (cap > SIZE_MAX / 2) ox_die("out of memory", 0); cap *= 2; }
        char *q = realloc(b->p, cap); if (!q) ox_die("out of memory", 0);
        b->p = q; b->cap = cap;
    }
    if (n) { memcpy(b->p + b->n, p, n); b->n += n; }
}
#define ox_sb_lit(b, s) ox_sb_add(b, s, sizeof s - 1)
static inline void ox_sb_int(ox_sb *b, int64_t v) { char d[24], *p = ox_digits_of(v, d + 24); ox_sb_add(b, p, (size_t)(d + 24 - p)); }
static inline void ox_sb_float(ox_sb *b, double v) { char d[32]; int n = ox_float_text(d, v); ox_sb_add(b, d, (size_t)n); }
static inline void ox_sb_quoted(ox_sb *b, ox_str s) {
    ox_sb_lit(b, "\"");
    for (int64_t i = 0; i < s.len; i++) {
        char c = s.p[i];
        if (c == '\n') ox_sb_lit(b, "\\n"); else if (c == '\t') ox_sb_lit(b, "\\t"); else if (c == '\r') ox_sb_lit(b, "\\r");
        else { if (c == '"' || c == '\\') ox_sb_lit(b, "\\"); ox_sb_add(b, &c, 1); }
    }
    ox_sb_lit(b, "\"");
}
static inline ox_str ox_sb_str(ox_sb *b) { ox_str s = ox_heap(b->p ? b->p : "", (int64_t)b->n); free(b->p); return s; }
static inline ox_str ox_str_fixed(double v, int places) { char b[400]; return ox_heap(b, snprintf(b, sizeof b, "%.*f", places, ox_show_float(v))); }   /* the largest float has 309 digits */
static int ox_argc; static char **ox_argv;
static ox_str ox_read(FILE *f, int stop, int l, bool *bad) {   /* up to the byte 'stop', or to the end if stop is EOF; bad: report a failure there instead of stopping */
    size_t n = 0, cap = 64; char *p = malloc(cap); int c;
    if (!p) ox_die("out of memory", l);
    while ((c = getc(f)) != EOF && c != stop) {
        if (n == cap) { p = cap > SIZE_MAX / 2 ? 0 : realloc(p, cap *= 2); if (!p) ox_die("out of memory", l); }
        p[n++] = (char)c;
    }
    if (ferror(f)) { if (!bad) ox_die("cannot read", l); *bad = true; free(p); return (ox_str){"", 0, 0}; }
    if (stop == '\n' && n && p[n - 1] == '\r') n--;
    ox_str s = ox_heap(p, (int64_t)n); free(p); return s;
}
static inline bool ox_eof(void) { fflush(stdout); int c = getc(stdin); if (c == EOF) return true; ungetc(c, stdin); return false; }
static inline ox_str ox_input(int l) { fflush(stdout); return ox_read(stdin, '\n', l, 0); }
static inline FILE *ox_open_read(ox_str path, int l) {   /* 0 on failure, with errno saying why */
    char *p = malloc((size_t)path.len + 1); if (!p) ox_die("out of memory", l);
    memcpy(p, path.p, (size_t)path.len); p[path.len] = 0;
    errno = 0;
    FILE *f = memchr(path.p, 0, (size_t)path.len) ? 0 : fopen(p, "rb"); free(p);
    return f;
}
static inline ox_str ox_read_file(ox_str path, int l) {
    FILE *f = ox_open_read(path, l);
    if (!f) ox_die("cannot open file", l);
    ox_str s = ox_read(f, EOF, l, 0); fclose(f); return s;
}
static inline ox_str ox_read_part(ox_str path, int64_t start, int64_t count, int l) {   /* up to count bytes from start */
    if (start < 0 || count < 0) ox_die("read_part() needs a start and a count of 0 or more", l);
    FILE *f = ox_open_read(path, l);
    if (!f) ox_die("cannot open file", l);
#ifdef _WIN32
#define OX_SEEK _fseeki64
#define OX_TELL _ftelli64
#else
#define OX_SEEK fseek
#define OX_TELL ftell
#endif
    if (OX_SEEK(f, 0, SEEK_END)) ox_die("cannot read file", l);
    int64_t size = OX_TELL(f);
    if (size < 0) ox_die("cannot read file", l);
    int64_t n = start >= size ? 0 : size - start < count ? size - start : count;
    if (!n) { fclose(f); return (ox_str){"", 0, 0}; }
    char *buffer = malloc((size_t)n); if (!buffer) ox_die("out of memory", l);
    if (OX_SEEK(f, start, SEEK_SET) || fread(buffer, 1, (size_t)n, f) != (size_t)n) ox_die("cannot read file", l);
    fclose(f);
    ox_str s = ox_heap(buffer, n); free(buffer); return s;
}
static inline const char *ox_try_load(ox_str path, ox_str *out, int l) {   /* 0, or why the file could not be read */
    FILE *f = ox_open_read(path, l);
    if (!f) return errno == ENOENT ? "no such file" : errno == EACCES ? "permission denied" : "cannot open file";
    bool bad = false;
    *out = ox_read(f, EOF, l, &bad); fclose(f);
    return bad ? "cannot read file" : 0;
}
static inline const char *ox_save(ox_str path, ox_str text, const char *mode, int l) {   /* 0, or why the file could not be written */
    char *p = malloc((size_t)path.len + 1); if (!p) ox_die("out of memory", l);
    memcpy(p, path.p, (size_t)path.len); p[path.len] = 0;
    errno = 0;
    FILE *f = memchr(path.p, 0, (size_t)path.len) ? 0 : fopen(p, mode); free(p);
    if (!f) return errno == ENOENT ? "no such file" : errno == EACCES ? "permission denied" : "cannot open file";
    bool bad = fwrite(text.p, 1, (size_t)text.len, f) != (size_t)text.len;
    return fclose(f) || bad ? "cannot write file" : 0;
}
static inline const char *ox_try_save(ox_str path, ox_str text, int l) { return ox_save(path, text, "wb", l); }
static inline void ox_write_file(ox_str path, ox_str text, int l) {
    if (ox_try_save(path, text, l)) ox_die("cannot write file", l);
}
static inline const char *ox_scan_int(ox_str s, int64_t *out) {   /* an optional '-' and digits, nothing else; returns what is wrong, or 0 */
    int64_t i = s.len && s.p[0] == '-', neg = i, r = 0; bool big = false;
    if (i == s.len) return "not a number";
    for (; i < s.len; i++) {
        if (s.p[i] < '0' || s.p[i] > '9') return "not a number";
        big |= __builtin_mul_overflow(r, 10, &r) | __builtin_sub_overflow(r, s.p[i] - '0', &r);
    }
    if (big || (!neg && r == INT64_MIN)) return "number does not fit in int";
    *out = neg ? r : -r; return 0;
}
static inline int64_t ox_parse_int(ox_str s, int l) { int64_t v; const char *e = ox_scan_int(s, &v); if (e) ox_die_text(e, s, l); return v; }
static inline bool ox_is_int(ox_str s) { int64_t v; return !ox_scan_int(s, &v); }
/* sort() and sort_by(): a quicksort written for each type, so comparing is not a call through a pointer. It turns into a
   heap sort if the pivots are bad, so it is never quadratic. */
#define OX_SORT(N, T, LT) \
static inline bool ox_lt_##N(T x, T y) { return LT; } \
static void ox_sift_##N(T *a, int64_t i, int64_t n) { \
    T v = a[i]; \
    for (int64_t c; (c = 2 * i + 1) < n; i = c) { if (c + 1 < n && ox_lt_##N(a[c], a[c + 1])) c++; if (!ox_lt_##N(v, a[c])) break; a[i] = a[c]; } \
    a[i] = v; \
} \
static void ox_quick_##N(T *a, int64_t n, int depth) { \
    while (n > 16) { \
        if (!depth--) { \
            for (int64_t i = n / 2; i--;) ox_sift_##N(a, i, n); \
            while (--n > 0) { T t = a[0]; a[0] = a[n]; a[n] = t; ox_sift_##N(a, 0, n); } \
            return; \
        } \
        T *m = a + (n - 1) / 2, *z = a + n - 1, t; \
        if (ox_lt_##N(*m, *a)) { t = *m; *m = *a; *a = t; } \
        if (ox_lt_##N(*z, *m)) { t = *m; *m = *z; *z = t; if (ox_lt_##N(*m, *a)) { t = *m; *m = *a; *a = t; } } \
        T p = *m; int64_t i = -1, j = n; \
        for (;;) { do i++; while (ox_lt_##N(a[i], p)); do j--; while (ox_lt_##N(p, a[j])); if (i >= j) break; t = a[i]; a[i] = a[j]; a[j] = t; } \
        j++;   /* recurse into the smaller side only, so the stack stays small */ \
        if (j < n - j) { ox_quick_##N(a, j, depth); a += j; n -= j; } else { ox_quick_##N(a + j, n - j, depth); n = j; } \
    } \
    for (int64_t i = 1; i < n; i++) { T v = a[i]; int64_t j = i; for (; j && ox_lt_##N(v, a[j - 1]); j--) a[j] = a[j - 1]; a[j] = v; } \
} \
static void ox_sort_##N(T *a, int64_t n) { \
    int64_t i = 1; while (i < n && !ox_lt_##N(a[i], a[i - 1])) i++; \
    if (i >= n) return;   /* already in order */ \
    int depth = 0; for (int64_t k = n; k > 1; k >>= 1) depth += 2; \
    ox_quick_##N(a, n, depth); \
}
OX_SORT(small_int, int64_t, x < y)
OX_SORT(double, double, x < y || (isnan(y) && !isnan(x)))
OX_SORT(ox_str, ox_str, ox_str_cmp(x, y) < 0)
static void ox_sort_int64_t(int64_t *a, int64_t n) {   /* long lists of ints: radix sort, one pass for each byte that differs */
    int64_t i = 1; while (i < n && a[i] >= a[i - 1]) i++;
    if (i >= n) return;
    int64_t *tmp = n < 512 ? 0 : malloc((size_t)n * sizeof *tmp);
    if (!tmp) { ox_sort_small_int(a, n); return; }   /* short, or no memory to spare */
    int64_t count[8][256] = {{0}}, *from = a, *to = tmp;
    const uint64_t sign = (uint64_t)1 << 63;   /* flipping it puts negative numbers first */
    for (i = 0; i < n; i++) { uint64_t u = (uint64_t)a[i] ^ sign; for (int b = 0; b < 8; b++) count[b][(u >> (8 * b)) & 255]++; }
    for (int b = 0; b < 8; b++) {
        int64_t *c = count[b], at = 0;
        if (c[(((uint64_t)a[0] ^ sign) >> (8 * b)) & 255] == n) continue;
        for (int v = 0; v < 256; v++) { int64_t here = c[v]; c[v] = at; at += here; }
        for (i = 0; i < n; i++) to[c[(((uint64_t)from[i] ^ sign) >> (8 * b)) & 255]++] = from[i];
        int64_t *t = from; from = to; to = t;
    }
    if (from != a) memcpy(a, from, (size_t)n * sizeof *a);
    free(tmp);
}
#define OX_BY(T, N, LT) typedef struct { T key; int64_t at; } ox_key_##T; OX_SORT(N, ox_key_##T, LT)
OX_BY(int64_t, cmp_int, x.key < y.key || (x.key == y.key && x.at < y.at))   /* ties keep their order */
OX_BY(double, cmp_double, ox_lt_double(x.key, y.key) || (!ox_lt_double(y.key, x.key) && x.at < y.at))
OX_BY(ox_str, by_ox_str, ox_str_cmp(x.key, y.key) < 0 || (ox_str_cmp(x.key, y.key) == 0 && x.at < y.at))
/* Long lists with int or float keys: a radix sort of the keys as unsigned bits. Only 'at' is read afterwards. */
typedef struct __attribute__((may_alias)) { uint64_t u; int64_t at; } ox_bits;
static void ox_radix_pairs(ox_bits *a, ox_bits *tmp, int64_t n) {
    int64_t count[8][256] = {{0}}; ox_bits *from = a, *to = tmp;
    for (int64_t i = 0; i < n; i++) for (int b = 0; b < 8; b++) count[b][(a[i].u >> (8 * b)) & 255]++;
    for (int b = 0; b < 8; b++) {
        int64_t *c = count[b], at = 0;
        if (c[(a[0].u >> (8 * b)) & 255] == n) continue;
        for (int v = 0; v < 256; v++) { int64_t here = c[v]; c[v] = at; at += here; }
        for (int64_t i = 0; i < n; i++) to[c[(from[i].u >> (8 * b)) & 255]++] = from[i];
        ox_bits *t = from; from = to; to = t;
    }
    if (from != a) memcpy(a, from, (size_t)n * sizeof *a);
}
static void ox_sort_by_int64_t(ox_key_int64_t *a, int64_t n) {
    ox_bits *tmp = n < 512 ? 0 : malloc((size_t)n * sizeof *tmp);
    if (!tmp) { ox_sort_cmp_int(a, n); return; }
    for (int64_t i = 0; i < n; i++) { uint64_t u = (uint64_t)a[i].key ^ ((uint64_t)1 << 63); memcpy(&a[i].key, &u, sizeof u); }
    ox_radix_pairs((ox_bits *)(void *)a, tmp, n);
    free(tmp);
}
static void ox_sort_by_double(ox_key_double *a, int64_t n) {
    ox_bits *tmp = n < 512 ? 0 : malloc((size_t)n * sizeof *tmp);
    if (!tmp) { ox_sort_cmp_double(a, n); return; }
    for (int64_t i = 0; i < n; i++) {   /* NaN last; -0.0 ties with 0.0 */
        double k = a[i].key == 0 ? 0.0 : a[i].key; uint64_t u;
        memcpy(&u, &k, sizeof u);
        u = isnan(k) ? UINT64_MAX : u >> 63 ? ~u : u | ((uint64_t)1 << 63);
        memcpy(&a[i].key, &u, sizeof u);
    }
    ox_radix_pairs((ox_bits *)(void *)a, tmp, n);
    free(tmp);
}
static uint64_t ox_seed[2];
static void ox_seed_init(void) {   /* a new seed each run, so outside input cannot be chosen to collide */
    FILE *f = fopen("/dev/urandom", "rb");
    if (!f || fread(ox_seed, 1, sizeof ox_seed, f) != sizeof ox_seed) { ox_seed[0] = (uint64_t)time(0); ox_seed[1] = (uint64_t)(uintptr_t)&f ^ (uint64_t)clock(); }
    if (f) fclose(f);
}
static inline uint64_t ox_hash_int64_t(int64_t k) {   /* 8 keys in a row share a randomly placed run of slots, so ids stay close in memory */
    uint64_t x = ((uint64_t)k >> 3) ^ ox_seed[0]; x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9u; x = (x ^ (x >> 27)) * 0x94d049bb133111ebu; return (x ^ (x >> 31)) + ((uint64_t)k & 7) * 0x100000001u;
}
#define OX_ROT(x, b) (((x) << (b)) | ((x) >> (64 - (b))))
#define OX_ROUND do { v0 += v1; v1 = OX_ROT(v1, 13) ^ v0; v0 = OX_ROT(v0, 32); v2 += v3; v3 = OX_ROT(v3, 16) ^ v2; v0 += v3; v3 = OX_ROT(v3, 21) ^ v0; v2 += v1; v1 = OX_ROT(v1, 17) ^ v2; v2 = OX_ROT(v2, 32); } while (0)
static inline uint64_t ox_hash_ox_str(ox_str s) {   /* SipHash-1-3 */
    uint64_t v0 = ox_seed[0] ^ 0x736f6d6570736575u, v1 = ox_seed[1] ^ 0x646f72616e646f6du, v2 = ox_seed[0] ^ 0x6c7967656e657261u, v3 = ox_seed[1] ^ 0x7465646279746573u, m;
    int64_t i = 0;
    for (; s.len - i >= 8; i += 8) { memcpy(&m, s.p + i, 8); v3 ^= m; OX_ROUND; v0 ^= m; }
    m = 0; memcpy(&m, s.p + i, (size_t)(s.len - i)); m ^= (uint64_t)s.len << 56;
    v3 ^= m; OX_ROUND; v0 ^= m; v2 ^= 0xff; OX_ROUND; OX_ROUND; OX_ROUND; return v0 ^ v1 ^ v2 ^ v3;
}
static inline bool ox_eq_int64_t(int64_t a, int64_t b) { return a == b; }
static inline bool ox_eq_ox_str(ox_str a, ox_str b) { return ox_str_eq(a, b); }
static inline int64_t ox_digits(ox_str s, int64_t i) { while (i < s.len && s.p[i] >= '0' && s.p[i] <= '9') i++; return i; }
static inline const char *ox_scan_float(ox_str s, double *out, int l) {   /* -12, 3.5, 1e9, -2.5e-3; returns what is wrong, or 0 */
    int64_t i = s.len && s.p[0] == '-', j = ox_digits(s, i);
    if (j == i) return "not a number";
    if (j < s.len && s.p[j] == '.') { i = j + 1; j = ox_digits(s, i); if (j == i) return "not a number"; }
    if (j < s.len && (s.p[j] == 'e' || s.p[j] == 'E')) { i = j + 1; if (i < s.len && (s.p[i] == '+' || s.p[i] == '-')) i++; j = ox_digits(s, i); if (j == i) return "not a number"; }
    if (j != s.len) return "not a number";
    char small[64], *c = s.len < 64 ? small : malloc((size_t)s.len + 1); if (!c) ox_die("out of memory", l);
    memcpy(c, s.p, (size_t)s.len); c[s.len] = 0; *out = strtod(c, 0); if (c != small) free(c);
    return isinf(*out) ? "number does not fit in float" : 0;
}
static inline double ox_parse_float(ox_str s, int l) { double v; const char *e = ox_scan_float(s, &v, l); if (e) ox_die_text(e, s, l); return v; }
static inline bool ox_is_float(ox_str s) { double v; return !ox_scan_float(s, &v, 0); }
static inline int64_t ox_int(double x, int l) { if (!(x >= -9223372036854775808.0 && x < 9223372036854775808.0)) ox_die("float does not fit in int", l); return (int64_t)x; }
#ifdef _WIN32
#include <windows.h>
#include <conio.h>
static LONG WINAPI ox_crash(EXCEPTION_POINTERS *e) { static int dying; if (e->ExceptionRecord->ExceptionCode != EXCEPTION_STACK_OVERFLOW) return EXCEPTION_CONTINUE_SEARCH; if (__atomic_exchange_n(&dying, 1, __ATOMIC_SEQ_CST)) Sleep(INFINITE); fflush(stdout); fputs("panic: stack overflow\n", stderr); fflush(stderr); _Exit(101); }
static void ox_guard(void) { static int on; ULONG room = 65536; SetThreadStackGuarantee(&room); if (!__atomic_exchange_n(&on, 1, __ATOMIC_SEQ_CST)) AddVectoredExceptionHandler(1, ox_crash); }
static void ox_term(void) { static int on; if (on) return; on = 1; HANDLE h = GetStdHandle(STD_OUTPUT_HANDLE); DWORD m; if (GetConsoleMode(h, &m)) SetConsoleMode(h, m | 4); }
static inline int64_t ox_time_ms(void) { return (int64_t)GetTickCount64(); }
#ifndef OX_UI
static inline int64_t ox_key(void) { ox_term(); if (!_kbhit()) return 0; int c = _getch(); if (c == 0 || c == 224) { c = _getch(); return c == 72 ? 1 : c == 80 ? 2 : c == 75 ? 3 : c == 77 ? 4 : 0; } return c; }
static inline void ox_sleep(int64_t ms) { fflush(stdout); if (ms > 0) Sleep((DWORD)ms); }
#endif
#else
#include <termios.h>
#include <unistd.h>
#include <signal.h>
#include <sys/select.h>
static struct termios ox_old; static int ox_raw;
static void ox_restore(void) { tcsetattr(0, TCSANOW, &ox_old); }
static void ox_sig(int s) { ox_restore(); _Exit(128 + s); }
static void ox_term(void) { static int on; if (on) return; on = 1; if (tcgetattr(0, &ox_old)) return; ox_raw = 1; struct termios t = ox_old; t.c_lflag &= ~(ICANON | ECHO); tcsetattr(0, TCSANOW, &t); atexit(ox_restore); signal(SIGINT, ox_sig); signal(SIGTERM, ox_sig); }
static _Thread_local char ox_alt[1 << 16];
static void ox_crash(int s) { static int dying; (void)s; if (__atomic_exchange_n(&dying, 1, __ATOMIC_SEQ_CST)) for (;;) pause(); if (ox_raw) ox_restore(); fflush(stdout); fputs("panic: stack overflow\n", stderr); ox_print_calls(); fflush(stderr); _Exit(101); }
static void ox_guard(void) { stack_t st = { .ss_sp = ox_alt, .ss_size = sizeof ox_alt }; sigaltstack(&st, 0); struct sigaction a; memset(&a, 0, sizeof a); a.sa_handler = ox_crash; a.sa_flags = SA_ONSTACK; sigaction(SIGSEGV, &a, 0); sigaction(SIGBUS, &a, 0); }
static int ox_byte(void) { fd_set f; FD_ZERO(&f); FD_SET(0, &f); struct timeval tv = {0, 0}; unsigned char c; if (select(1, &f, 0, 0, &tv) <= 0 || read(0, &c, 1) != 1) return 0; return c; }
static inline int64_t ox_key(void) { ox_term(); int c = ox_byte(); if (c != 27) return c; if (ox_byte() != '[') return 27; c = ox_byte(); return c == 'A' ? 1 : c == 'B' ? 2 : c == 'D' ? 3 : c == 'C' ? 4 : 0; }
static inline void ox_sleep(int64_t ms) { fflush(stdout); if (ms > 0) { struct timespec t = { ms / 1000, (ms % 1000) * 1000000 }; nanosleep(&t, 0); } }
static inline int64_t ox_time_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (int64_t)t.tv_sec * 1000 + t.tv_nsec / 1000000; }
#endif
static inline ox_str ox_env(ox_str name) {   /* a slice does not end in a zero byte, so the name is copied */
    char key[256];
    if (name.len >= (int64_t)sizeof key || memchr(name.p, 0, (size_t)name.len)) return (ox_str){"", 0, 0};
    memcpy(key, name.p, (size_t)name.len); key[name.len] = 0;
    const char *v = getenv(key);
    return v ? (ox_str){v, (int64_t)strlen(v), 0} : (ox_str){"", 0, 0};
}
static inline int64_t ox_random(int64_t n, int l) { static uint64_t x; if (n <= 0) ox_die("random() needs a positive number", l); if (!x) { const char *e = getenv("OXY_SEED"); x = (e ? strtoull(e, 0, 10) : (uint64_t)time(0)) | 1; } x ^= x << 13; x ^= x >> 7; x ^= x << 17; return (int64_t)(x % (uint64_t)n); }
'''

FS_RUNTIME = r'''
#include <dirent.h>
#include <sys/stat.h>
static inline int ox_kind(ox_str path, int l) {   /* 1 a file, 2 a folder, 0 anything else */
    char *p = ox_cstr(path, l);
#ifdef _WIN32
    size_t n = strlen(p);   /* Windows stat() rejects  folder/  */
    while (n > 1 && (p[n - 1] == '/' || p[n - 1] == '\\') && p[n - 2] != ':') p[--n] = 0;
#endif
    struct stat st; int kind = stat(p, &st) ? 0 : S_ISREG(st.st_mode) ? 1 : S_ISDIR(st.st_mode) ? 2 : 0;
    free(p); return kind;
}
static inline bool ox_is_file(ox_str path, int l) { return ox_kind(path, l) == 1; }
static inline bool ox_is_dir(ox_str path, int l) { return ox_kind(path, l) == 2; }
static inline void ox_append_file(ox_str path, ox_str text, int l) {
    if (ox_save(path, text, "ab", l)) ox_die("cannot write file", l);
}
#ifdef _WIN32
#include <direct.h>
#include <io.h>
__declspec(dllimport) int __stdcall MoveFileExA(const char *, const char *, unsigned long);
#define OX_MKDIR(p) _mkdir(p)
#define OX_UNLINK(p) _unlink(p)
#define OX_RENAME(a, b) (!MoveFileExA(a, b, 1 /* replace an existing file */))
#else
#include <unistd.h>
#define OX_MKDIR(p) mkdir(p, 0777)
#define OX_UNLINK(p) unlink(p)
#define OX_RENAME(a, b) rename(a, b)
#endif
static inline bool ox_make_dir(ox_str path, int l) {   /* true when the folder is there afterwards */
    char *p = ox_cstr(path, l); bool made = !OX_MKDIR(p); free(p);
    return made || ox_kind(path, l) == 2;
}
static inline bool ox_remove_file(ox_str path, int l) { char *p = ox_cstr(path, l); bool ok = !OX_UNLINK(p); free(p); return ok; }
static inline bool ox_rename_file(ox_str from, ox_str to, int l) {
    char *a = ox_cstr(from, l), *b = ox_cstr(to, l); bool ok = !OX_RENAME(a, b); free(a); free(b); return ok;
}
static int ox_name_order(const void *a, const void *b) { return strcmp(*(char *const *)a, *(char *const *)b); }
static inline char **ox_names(ox_str path, int64_t *count, int l) {   /* sorted, since the system's order is arbitrary */
    char *p = ox_cstr(path, l); DIR *d = opendir(p); free(p);
    if (!d) ox_die("cannot open folder", l);
    char **names = 0; size_t n = 0, cap = 0; struct dirent *e;
    while ((errno = 0, e = readdir(d))) {
        if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
        if (n == cap) { cap = cap ? 2 * cap : 16; names = realloc(names, cap * sizeof *names); if (!names) ox_die("out of memory", l); }
        size_t size = strlen(e->d_name) + 1;
        if (!(names[n] = malloc(size))) ox_die("out of memory", l);
        memcpy(names[n++], e->d_name, size);
    }
    if (errno) ox_die("cannot read folder", l);
    closedir(d);
    if (n) qsort(names, n, sizeof *names, ox_name_order);
    *count = (int64_t)n; return names;
}
'''

UI_RUNTIME = r'''
#ifndef _WIN32
#error "window(), rect(), text(), show() and running() need Windows"
#endif
static HWND ox_win; static HDC ox_dc; static int ox_w, ox_h, ox_alive;
static HFONT ox_font; static unsigned ox_high;
/* each entry: the value key() returns, the character as typed (0 for none), and where a click was */
typedef struct { int key, ch, x, y; } ox_event;
static ox_event ox_keys[64], ox_last; static unsigned ox_in, ox_out; static int ox_mx, ox_my;
static void ox_push(int k, int ch, int x, int y) { if (ox_in - ox_out < 64) ox_keys[ox_in++ % 64] = (ox_event){k, ch, x, y}; }
static LRESULT CALLBACK ox_proc(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_KEYDOWN) { int k = w == VK_UP ? 1 : w == VK_DOWN ? 2 : w == VK_LEFT ? 3 : w == VK_RIGHT ? 4 : 0; if (k) ox_push(k, 0, 0, 0); }
    else if (m == WM_LBUTTONDOWN) ox_push(5, 0, (short)LOWORD(l), (short)HIWORD(l));
    else if (m == WM_CHAR) {
        unsigned c = (unsigned)w;
        if (c >= 0xD800 && c < 0xDC00) { ox_high = c; return 0; }   /* half of a character beyond U+FFFF */
        if (c >= 0xDC00 && c < 0xE000) c = 0x10000 + ((ox_high - 0xD800) << 10) + (c - 0xDC00);
        if (c >= 32 || c == 8 || c == 9 || c == 13 || c == 27) ox_push(c >= 'A' && c <= 'Z' ? (int)c + 32 : (int)c, c >= 32 && c != 127 ? (int)c : 0, 0, 0);
    }
    else if (m == WM_PAINT) { PAINTSTRUCT p; HDC d = BeginPaint(h, &p); BitBlt(d, 0, 0, ox_w, ox_h, ox_dc, 0, 0, SRCCOPY); EndPaint(h, &p); return 0; }
    else if (m == WM_CLOSE) { ox_alive = 0; ShowWindow(h, SW_HIDE); return 0; }
    return DefWindowProcW(h, m, w, l);
}
static void ox_pump(void) { MSG m; while (PeekMessageW(&m, 0, 0, 0, PM_REMOVE)) { TranslateMessage(&m); DispatchMessageW(&m); } }
static int ox_wide(ox_str s, WCHAR *out, int room) {   /* UTF-8 to the UTF-16 that Windows draws */
    int n = s.len ? MultiByteToWideChar(CP_UTF8, 0, s.p, s.len > room ? room : (int)s.len, out, room - 1) : 0;
    out[n] = 0; return n;
}
static void ox_window(ox_str name, int64_t w, int64_t h) {
    WCHAR title[256]; ox_wide(name, title, 256);
    if (ox_win || w < 1 || h < 1 || w > 8192 || h > 8192) ox_die("window() needs one call with a size from 1 to 8192", -0);
    SetProcessDPIAware();
    WNDCLASSW c = {0}; c.lpfnWndProc = ox_proc; c.hInstance = GetModuleHandleW(0); c.hCursor = LoadCursorW(0, (LPCWSTR)IDC_ARROW); c.lpszClassName = L"oxygen";
    RegisterClassW(&c);
    DWORD style = WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX;
    RECT r = {0, 0, (LONG)w, (LONG)h}; AdjustWindowRect(&r, style, FALSE);
    ox_w = (int)w; ox_h = (int)h;
    ox_win = CreateWindowW(L"oxygen", title, style, CW_USEDEFAULT, CW_USEDEFAULT, r.right - r.left, r.bottom - r.top, 0, 0, c.hInstance, 0);
    if (!ox_win) ox_die("cannot open a window", 0);
    HDC d = GetDC(ox_win); ox_dc = CreateCompatibleDC(d); SelectObject(ox_dc, CreateCompatibleBitmap(d, ox_w, ox_h)); ReleaseDC(ox_win, d);
    ox_font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI"); SelectObject(ox_dc, ox_font);
    ox_alive = 1; ShowWindow(ox_win, SW_SHOW); SetForegroundWindow(ox_win);
}
static COLORREF ox_rgb(int64_t c) { return RGB((c >> 16) & 255, (c >> 8) & 255, c & 255); }
static void ox_rect(int64_t x, int64_t y, int64_t w, int64_t h, int64_t color) {
    if (!ox_dc) return;
    RECT r = {(LONG)x, (LONG)y, (LONG)(x + w), (LONG)(y + h)};
    SetDCBrushColor(ox_dc, ox_rgb(color)); FillRect(ox_dc, &r, (HBRUSH)GetStockObject(DC_BRUSH));
}
static void ox_triangle(int64_t x1, int64_t y1, int64_t x2, int64_t y2, int64_t x3, int64_t y3, int64_t color) {
    if (!ox_dc) return;
    POINT p[3] = {{(LONG)x1, (LONG)y1}, {(LONG)x2, (LONG)y2}, {(LONG)x3, (LONG)y3}};
    SetDCBrushColor(ox_dc, ox_rgb(color)); SetDCPenColor(ox_dc, ox_rgb(color));
    SelectObject(ox_dc, GetStockObject(DC_BRUSH)); SelectObject(ox_dc, GetStockObject(DC_PEN));
    Polygon(ox_dc, p, 3);   /* the pen covers the edges, so triangles that share one leave no gap */
}
static void ox_text_str(int64_t x, int64_t y, ox_str s, int64_t color) {
    if (!ox_dc) return;
    WCHAR wide[2048]; int n = ox_wide(s, wide, 2048);
    SetBkMode(ox_dc, TRANSPARENT); SetTextColor(ox_dc, ox_rgb(color)); TextOutW(ox_dc, (int)x, (int)y, wide, n);
}
static void ox_text_int(int64_t x, int64_t y, int64_t v, int64_t color) { char b[32]; snprintf(b, sizeof b, "%lld", (long long)v); ox_text_str(x, y, (ox_str){b, (int64_t)strlen(b), 0}, color); }
static void ox_show(void) { if (!ox_win) return; InvalidateRect(ox_win, 0, FALSE); UpdateWindow(ox_win); ox_pump(); }
static bool ox_running(void) { ox_pump(); return ox_alive; }
static int64_t ox_key(void) {
    ox_pump(); ox_last = ox_in == ox_out ? (ox_event){0, 0, 0, 0} : ox_keys[ox_out++ % 64];
    if (ox_last.key == 5) { ox_mx = ox_last.x; ox_my = ox_last.y; }
    return ox_last.key;
}
static int64_t ox_mouse_x(void) { return ox_mx; }   /* where the last click that key() returned was */
static int64_t ox_mouse_y(void) { return ox_my; }
static ox_str ox_key_text(void) {   /* the character the last key() read, as typed, in UTF-8 */
    unsigned c = (unsigned)ox_last.ch; char b[4]; int n = 0;
    if (!c) return (ox_str){"", 0, 0};
    if (c < 0x80) b[n++] = (char)c;
    else if (c < 0x800) { b[n++] = (char)(0xC0 | c >> 6); b[n++] = (char)(0x80 | (c & 63)); }
    else if (c < 0x10000) { b[n++] = (char)(0xE0 | c >> 12); b[n++] = (char)(0x80 | (c >> 6 & 63)); b[n++] = (char)(0x80 | (c & 63)); }
    else { b[n++] = (char)(0xF0 | c >> 18); b[n++] = (char)(0x80 | (c >> 12 & 63)); b[n++] = (char)(0x80 | (c >> 6 & 63)); b[n++] = (char)(0x80 | (c & 63)); }
    return ox_heap(b, n);
}
static void ox_sleep(int64_t ms) { fflush(stdout); ox_pump(); if (ms > 0) Sleep((DWORD)ms); ox_pump(); }
'''

# run(): no shell is involved, so each argument reaches the program exactly as it is
PROC_RUNTIME = r'''
#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#else
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>
extern char **environ;
#endif
typedef struct { char *p; size_t len, cap; } ox_buf;
static void ox_buf_add(ox_buf *b, const char *s, size_t n, int l) {
    if (b->len + n > b->cap) {
        size_t c = b->cap ? b->cap : 4096; while (c < b->len + n) c *= 2;
        char *p = realloc(b->p, c); if (!p) ox_die("out of memory", l);
        b->p = p; b->cap = c;
    }
    if (n) memcpy(b->p + b->len, s, n);
    b->len += n;
}
static int64_t ox_run(const ox_str *args, int64_t n, ox_str *out, int l) {
    if (n < 1) ox_die("run() needs the name of a program", l);
    char **argv = malloc(((size_t)n + 1) * sizeof *argv); if (!argv) ox_die("out of memory", l);
    for (int64_t i = 0; i < n; i++) argv[i] = ox_cstr(args[i], l);
    argv[n] = 0;
    ox_buf got = {0, 0, 0}; char chunk[4096]; int64_t code = 127;   /* 127: it could not be started */
    fflush(stdout);
#ifdef _WIN32
    ox_buf cmd = {0, 0, 0};
    for (int64_t i = 0; i < n; i++) {   /* quoted the way C programs take a command line apart */
        ox_buf_add(&cmd, i ? " \"" : "\"", i ? 2 : 1, l);
        size_t slashes = 0;
        for (const char *p = argv[i]; *p; p++) {
            if (*p == '"') for (size_t k = 0; k <= slashes; k++) ox_buf_add(&cmd, "\\", 1, l);
            slashes = *p == '\\' ? slashes + 1 : 0;
            ox_buf_add(&cmd, p, 1, l);
        }
        for (size_t k = 0; k < slashes; k++) ox_buf_add(&cmd, "\\", 1, l);
        ox_buf_add(&cmd, "\"", 1, l);
    }
    ox_buf_add(&cmd, "", 1, l);
    /* batch files go through cmd.exe, which reads arguments as commands: not started */
    size_t len = strlen(argv[0]); while (len && (argv[0][len - 1] == ' ' || argv[0][len - 1] == '.')) len--;
    int batch = len >= 4 && (!_strnicmp(argv[0] + len - 4, ".bat", 4) || !_strnicmp(argv[0] + len - 4, ".cmd", 4));
    SECURITY_ATTRIBUTES inherit = {sizeof inherit, 0, TRUE}; HANDLE rd, wr;
    if (!batch && CreatePipe(&rd, &wr, &inherit, 0)) {
        SetHandleInformation(rd, HANDLE_FLAG_INHERIT, 0);
        STARTUPINFOA si; PROCESS_INFORMATION pi; memset(&si, 0, sizeof si); si.cb = sizeof si;
        si.dwFlags = STARTF_USESTDHANDLES; si.hStdOutput = wr;
        si.hStdInput = GetStdHandle(STD_INPUT_HANDLE); si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
        BOOL ok = CreateProcessA(0, cmd.p, 0, 0, TRUE, 0, 0, 0, &si, &pi);
        CloseHandle(wr);
        if (ok) {
            DWORD k, status = 127;
            while (ReadFile(rd, chunk, sizeof chunk, &k, 0) && k) ox_buf_add(&got, chunk, k, l);
            WaitForSingleObject(pi.hProcess, INFINITE); GetExitCodeProcess(pi.hProcess, &status);
            code = (int64_t)status; CloseHandle(pi.hProcess); CloseHandle(pi.hThread);
        }
        CloseHandle(rd);
    }
    free(cmd.p);
#else
    int fd[2];
    if (!pipe(fd)) {
        posix_spawn_file_actions_t acts; pid_t pid;
        posix_spawn_file_actions_init(&acts);
        posix_spawn_file_actions_addclose(&acts, fd[0]);
        posix_spawn_file_actions_adddup2(&acts, fd[1], 1);
        posix_spawn_file_actions_addclose(&acts, fd[1]);
        int failed = posix_spawnp(&pid, argv[0], &acts, 0, argv, environ);
        posix_spawn_file_actions_destroy(&acts);
        close(fd[1]);
        if (!failed) {
            for (;;) {
                ssize_t k = read(fd[0], chunk, sizeof chunk);
                if (k > 0) ox_buf_add(&got, chunk, (size_t)k, l);
                else if (k == 0 || errno != EINTR) break;
            }
            int status = 0; pid_t done;
            while ((done = waitpid(pid, &status, 0)) < 0 && errno == EINTR) {}
            if (done == pid) code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        }
        close(fd[0]);
    }
#endif
    for (int64_t i = 0; i < n; i++) free(argv[i]);
    free(argv);
    *out = ox_heap(got.len ? got.p : "", (int64_t)got.len);
    free(got.p);
    return code;
}
'''

# ---------- driver ----------
LTO_FROM = 400_000   # characters of C, about 2,000 lines of Oxygen
HUGE_FROM = 2_500_000   # characters of C: above this 'run' optimises less, so that it starts much sooner

def find_cc():
    if os.environ.get('OXY_CC'): return os.environ['OXY_CC'].split()
    for c in ('clang', 'gcc'):
        if shutil.which(c): return [c]
    if shutil.which('zig'): return ['zig', 'cc']
    sys.exit("oxy: no C compiler found. Install clang, gcc or zig (or set OXY_CC).")

def deep(work):
    """Runs work() with room to recurse: long 'else if' chains and long expressions nest one level per part."""
    done = []
    def run():
        try: done.append((True, work()))
        except BaseException as x: done.append((False, x))
    limit = sys.getrecursionlimit()
    try:
        old = threading.stack_size(512 << 20)   # reserved, and only used as far as needed
        sys.setrecursionlimit(100000)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        threading.stack_size(old)
    except (ValueError, RuntimeError, MemoryError): run()   # no big stack on this system
    else: thread.join()
    finally: sys.setrecursionlimit(max(limit, sys.getrecursionlimit()) if not done else limit)
    ok, value = done[0]
    if ok: return value
    raise value

CACHE_SIZE = 50   # programs kept by  oxy run

def cache_folder():
    """Where oxy run keeps compiled programs, or None. It is the user's own folder, never a shared one such as /tmp."""
    if os.environ.get('OXY_NO_CACHE'): return None
    base = os.environ.get('LOCALAPPDATA') if os.name == 'nt' else os.environ.get('XDG_CACHE_HOME') or os.path.expanduser('~/.cache')
    if not base or not os.path.isabs(base): return None
    folder = os.path.join(base, 'oxygen')
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        if os.name != 'nt' and (os.stat(folder).st_uid != os.getuid() or os.stat(folder).st_mode & 0o022): return None
    except OSError: return None
    return folder

def cache_name(code, command):
    """A name that changes with anything that changes the program: its C, the flags, the compiler and the machine."""
    compiler = shutil.which(command[0]) or command[0]
    try: stamp = (os.path.realpath(compiler), os.stat(compiler).st_size, os.stat(compiler).st_mtime_ns)
    except OSError: return None
    what = repr((code, command, stamp, sys.platform, platform.machine()))
    return hashlib.sha256(what.encode('utf-8', 'surrogatepass')).hexdigest()[:32] + '.exe'

def keep(exe, kept):
    """Puts a copy of exe in the cache and drops the programs that have not been run for longest. Failing is harmless."""
    try:
        part = f"{kept}.{os.getpid()}"
        shutil.copy2(exe, part)
        os.replace(part, kept)   # all at once, so another oxy never runs half a file
        folder = os.path.dirname(kept)
        old = sorted((os.path.join(folder, f) for f in os.listdir(folder) if f.endswith('.exe')), key=os.path.getmtime)
        for path in old[:-CACHE_SIZE]: os.remove(path)
    except OSError: pass

def plain_message(msg):
    """An error message without the compiler's internal names."""
    msg = re.sub(r'\bOx([TU])\b|\box_(?=xs\b|f\b)|\$\.', lambda m: m[1] or '', msg)
    return re.sub(r"'(?:\w+\.)?lambda\$[\d_]+'", 'this anonymous function', re.sub(r'\$\$\d+', '', msg))   # the numbers of generic copies

def main():
    a = sys.argv[1:]
    if a[:1] in (['lsp'], ['lsp-check']):
        import oxylsp
        return oxylsp.serve() if a[0] == 'lsp' else oxylsp.check_stdin()
    # One short run that builds millions of small objects and no cycles worth freeing: the collector only costs time.
    # The language server above stays running, so it keeps it.
    gc.disable()
    if a[:1] == ['fmt']:
        paths = [x for x in a[1:] if x != '--check']
        if not paths or any(not p.endswith('.og') for p in paths): sys.exit("usage: oxy fmt [--check] file.og...")
        sys.exit(fmt(paths, '--check' in a))
    if a[:1] and a[0] in ('add', 'install', 'update', 'remove'): return oxypkg.command(a)
    usage = ("usage: oxy run|build|check|c|test|fmt file.og [-o output] [--native] [--quick] [--debug] [--trace]\n       oxy run file.og [--native] [--quick] [--trace] [--] arguments...\n       oxy add|install|update|remove   (packages)\n       oxy lsp   (language server for editors)")
    if len(a) < 2 or a[0] not in ('run', 'build', 'check', 'c', 'test'): sys.exit(usage)
    cmd, path = a[0], None
    quick = trace = False
    rest, out, native, debug = a[1:], None, False, False   # our options may stand before or after the file; what follows belongs to the program
    while rest:
        if rest[0] == '--native': native = True; rest = rest[1:]
        elif rest[0] == '--quick' and cmd in ('run', 'build', 'test'): quick = True; rest = rest[1:]
        elif rest[0] == '--debug' and cmd in ('build', 'c'): debug = True; rest = rest[1:]
        elif rest[0] == '--trace' and cmd in ('run', 'build', 'test', 'c'): trace = True; rest = rest[1:]
        elif rest[0] == '-o' and len(rest) > 1: out = rest[1]; rest = rest[2:]
        elif path is None and not rest[0].startswith('-'): path = rest[0]; rest = rest[1:]
        else: break
    if path is None: sys.exit(usage)
    if rest[:1] == ['--']: rest = rest[1:]
    if rest and cmd != 'run': sys.exit(f"oxy: unexpected argument '{rest[0]}'")
    if not path.endswith('.og'): sys.exit("oxy: source files end in .og")
    files = []
    def translate():
        gen = Gen(*load(path, files))
        gen.folder = os.path.dirname(path) or '.'
        gen.debug = files if debug else None
        gen.trace = trace
        gen.checking = cmd == 'check'   # a module has no main() and can still be checked
        return gen, gen.program(cmd == 'test')
    try:
        gen, code = deep(translate)
        names = ', '.join('"' + re.sub(r'(["\\\\?])', r'\\\1', os.path.basename(f)) + '"' for f, _ in files)
        code = f"static const char *const ox_files[] = {{{names}}};\n" + code
    except (OSError, oxypkg.Fail) as x: sys.exit(f"oxy: {x}")
    except (Err, Errors) as caught:
        found = caught.found if isinstance(caught, Errors) else [caught]
        for x in found:
            number, line = divmod(x.line, SPAN)
            file, src = files[number]
            lines = src.split('\n')
            shown, where = "", f"{file}:{line}"
            col = getattr(x.line, 'col', 0)
            if col: where += f":{col}"
            if 0 < line <= len(lines):
                text = lines[line - 1].strip()
                shown = f"\n    {text}"
                # no caret under the first thing on a line: that would say no more than the line number
                at = col - 1 - (len(lines[line - 1]) - len(lines[line - 1].lstrip()))
                if col and at > 0: shown += "\n    " + ''.join(ch if ch == '\t' else ' ' for ch in text[:at]).ljust(at) + "^"
            msg = plain_message(x.msg)
            print(f"{where}: error: {msg}{shown}", file=sys.stderr)
        if len(found) > 1: print(f"{len(found)} errors" + (" (stopped there)" if len(found) >= MAX_ERRORS else ""), file=sys.stderr)
        sys.exit(1)
    except RecursionError: sys.exit(f"oxy: {path}: an expression or block is nested too deeply; split it up")
    if cmd == 'check': return print("ok")
    if cmd == 'c': return print(code)
    exe = out if out else os.path.splitext(path)[0] + ('.exe' if os.name == 'nt' else '')
    with tempfile.TemporaryDirectory() as d:
        if cmd in ('run', 'test'): exe = os.path.join(d, 'out.exe')
        cfile = os.path.join(d, 'out.c')
        with open(cfile, 'w', encoding='utf-8') as f: f.write(code)
        opt = (['-O1'] if len(code) > HUGE_FROM else ['-O2']) if cmd == 'run' else ['-O3', '-funroll-loops']   # gcc does not unroll checked loops at -O3 alone
        if quick: opt = ['-O0']   # builds several times sooner; the program runs slower
        if debug: opt = ['-g', '-O0']
        if (debug or quick) and 'zig' in find_cc(): opt.append('-fno-sanitize=undefined')   # zig checks C undefined behaviour at -O0
        compiler = find_cc()
        # Only gcc can share one big C file between cores, so it is preferred for large programs when no compiler was asked for
        if (len(code) > LTO_FROM and (os.cpu_count() or 1) > 1 and not (quick or debug or os.environ.get('OXY_CC'))
                and sys.platform.startswith('linux') and shutil.which('gcc')): compiler = ['gcc']
        cc = os.path.basename(compiler[0])
        if 'clang' in cc or 'zig' in compiler: opt.append('-fbracket-depth=100000')   # clang stops at 256 nested blocks
        if native: opt.append('-march=native')
        if sys.platform.startswith('linux'): opt.append('-fstack-clash-protection')   # big frames must not jump the guard page
        libs = (['-lgdi32', '-luser32'] if '#define OX_UI' in code else []) if os.name == 'nt' or '#define OX_UI' in code else ['-lm']
        linked = re.findall(r'(?m)^/\* ox link (\S+) \*/$', code)
        # a name ending in .c is the program's own file; headers next to the program are found with -iquote
        sources = [os.path.join(gen.folder, l) for l in linked if l.endswith('.c')]
        libs = [*(f'-l{l}' for l in linked if not l.endswith('.c')), *libs]
        base = [*compiler, '-std=c11', *opt, '-Wno-tautological-compare', '-iquote', gen.folder, cfile, *sources, '-o', exe, *libs]
        threads = '#pragma omp parallel' in code
        # A program that calls C depends on headers, .c files and libraries that may change unseen, so it is always rebuilt.
        folder = cache_folder() if cmd == 'run' and not native and '\n/* ox extern */\n' not in code else None
        name = folder and cache_name(code, [*compiler, *opt, *libs, str(threads)])   # no paths: the same program anywhere
        kept = name and os.path.join(folder, name)
        if kept and os.path.isfile(kept):
            try:
                os.utime(kept)
                sys.exit(subprocess.run([kept, *rest]).returncode)
            except OSError: pass   # removed or unusable: build it again
        r = None
        # gcc works through one big C file on a single core; with -flto it shares the work between all of them
        if len(code) > LTO_FROM and (os.cpu_count() or 1) > 1 and 'gcc' in cc and not (quick or debug or sources):
            r = subprocess.run(base + ['-flto=auto'] + (['-fopenmp'] if threads else []), capture_output=True)
        if r is None or r.returncode:   # not tried, or this gcc cannot do it
            r = subprocess.run(base + (['-fopenmp'] if threads else []), capture_output=threads)
        if r.returncode and threads and not os.environ.get('OXY_CC') and base[0] == 'clang' and shutil.which('gcc'):
            r = subprocess.run(['gcc', *[a for a in base[1:] if not a.startswith('-fbracket-depth')], '-fopenmp'], capture_output=True)   # clang often comes without OpenMP
        if r.returncode and threads:
            kept = None   # not kept, so the warning is repeated and a fixed compiler is picked up
            print("oxy: warning: OpenMP not available, building single-threaded", file=sys.stderr)
            r = subprocess.run(base)
        if r.returncode:
            declared = '\n/* ox extern */\n' in code
            sys.exit("oxy: the C compiler failed: check your extern declarations against their headers, your own .c files, and that linked libraries are installed" if declared else "oxy: C compiler failed (this is an oxy bug)")
        if kept: keep(exe, kept)
        if cmd == 'run': sys.exit(subprocess.run([exe, *rest]).returncode)
        if cmd == 'test':   # each test in its own process, so a panic fails only that one
            failed = 0
            for i, name in enumerate(gen.tests):
                sys.stdout.flush()
                ok = subprocess.run([exe, str(i)]).returncode == 0
                print("ok  " if ok else "FAIL", name, flush=True)
                failed += not ok
            print(f"{len(gen.tests) - failed} passed, {failed} failed")
            sys.exit(1 if failed else 0)

if __name__ == '__main__': main()
