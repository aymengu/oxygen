"""Oxygen packages:  oxy add | install | update | remove

A package is a git repository with <name>.og at its top. A project lists what it uses in oxy.json:
    "dependencies"  what you asked for: {name: {"git": ..., "ref": ...}}
    "lock"          every package in use, theirs too, with the commit it is pinned to
The files are put in oxy_modules/ next to oxy.json."""
import json, os, re, shutil, stat, subprocess, sys, tempfile

MANIFEST, FOLDER, MARK = 'oxy.json', 'oxy_modules', '.oxy_commit'
USAGE = "usage: oxy add <git url or folder> [--ref tag|branch|commit]\n       oxy install | oxy update [name] | oxy remove <name>"
BUILT_IN = {'json'}   # modules that come with Oxygen

class Fail(Exception): pass

def find_root(folder):
    """The nearest folder at or above this one that has an oxy.json, or None."""
    folder = os.path.abspath(folder or '.')
    while True:
        if os.path.isfile(os.path.join(folder, MANIFEST)): return folder
        up = os.path.dirname(folder)
        if up == folder: return None
        folder = up

def read(folder):
    path = os.path.join(folder, MANIFEST)
    if not os.path.isfile(path): return {'dependencies': {}, 'lock': {}}
    try:
        with open(path, encoding='utf-8-sig') as f: data = json.load(f)
        data.setdefault('dependencies', {}); data.setdefault('lock', {})
        for table in (data['dependencies'], data['lock']):
            for name, spec in table.items():
                check_name(name)
                if not isinstance(spec['git'], str): raise Fail(f"{path}: '{name}' needs \"git\": \"...\"")
                for key in ('git', 'ref', 'commit'):   # never let a value pass as a git option
                    if str(spec.get(key, '')).startswith('-'): raise Fail(f"{path}: '{name}': \"{key}\" cannot start with '-'")
    except (ValueError, KeyError, TypeError, AttributeError) as x: raise Fail(f"{path}: not a valid oxy.json ({x})")
    return data

def check_name(name):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', name): raise Fail(f"'{name}' cannot be a package name: use letters, digits and _")
    if name in BUILT_IN: raise Fail(f"'{name}' comes with Oxygen, so a package cannot use that name")

def git(*args, cwd=None):
    env = {**os.environ, 'GIT_ALLOW_PROTOCOL': 'file:git:http:https:ssh'}   # no transports that run commands
    try: r = subprocess.run(['git', *args], cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors='replace')
    except FileNotFoundError: raise Fail("packages need git, which was not found")
    if r.returncode: raise Fail(f"git {args[0]} failed:\n{r.stderr.strip()}")
    return r.stdout.strip()

def local(base, url):
    """The folder that url names, if it is one on this machine, else None."""
    path = os.path.join(base, os.path.expanduser(url))
    return os.path.abspath(path) if os.path.isdir(path) else None

def delete(folder):
    def writable(call, path, _):   # git marks its files read-only, which stops Windows removing them
        os.chmod(path, stat.S_IWRITE); call(path)
    if os.path.isdir(folder): shutil.rmtree(folder, onerror=writable)

def fetch(source, ref, into):
    """Clones source into the folder at ref and returns the commit."""
    git('clone', '--quiet', '--', source, into)
    for name in (f'origin/{ref}', ref):   # a branch is only there as origin/name
        try: commit = git('rev-parse', '--verify', '--quiet', name + '^{commit}', cwd=into); break
        except Fail: commit = None
    if not commit: raise Fail(f"{source}: there is no '{ref}'")
    git('checkout', '--quiet', commit, cwd=into)
    delete(os.path.join(into, '.git'))
    for folder, dirs, names in os.walk(into):   # a link could point anywhere on this machine
        for n in dirs + names:
            if os.path.islink(os.path.join(folder, n)): raise Fail(f"{source}: packages cannot contain symbolic links ({n})")
    with open(os.path.join(into, MARK), 'w') as f: f.write(commit)
    return commit

def installed(folder):
    try:
        with open(os.path.join(folder, MARK)) as f: return f.read()
    except OSError: return None

def sync(root, data, renew=()):
    """Makes oxy_modules and the lock match the dependencies. renew: names to resolve again, or True for all.
    Nothing is changed unless every package can be had."""
    modules = os.path.join(root, FOLDER)
    stage = tempfile.mkdtemp(prefix='.oxy-', dir=root)
    try:
        lock, ready, asked = {}, {}, {}
        queue = [(name, spec, root, None) for name, spec in data['dependencies'].items()]   # direct ones first, so they win
        while queue:
            name, spec, base, parent = queue.pop(0)
            url, ref = spec['git'], spec.get('ref', 'HEAD')
            path = local(base, url)
            if parent and path and not local(root, data['lock'].get(parent, {}).get('git', '')):
                raise Fail(f"package '{parent}' came from a server but depends on a folder of this machine ({url})")
            source = path or url
            if name in asked:
                other_source, other_ref, by_you = asked[name]
                if other_source != source or (other_ref != ref and not by_you):
                    raise Fail(f"two different packages are wanted as '{name}': {other_source} ({other_ref}) and {source} ({ref})."
                               " Add the one you want yourself with oxy add")
                continue
            asked[name] = source, ref, parent is None
            kept = os.path.relpath(path, root).replace(os.sep, '/') if path else url
            old = data['lock'].get(name, {})
            commit = None if renew is True or name in renew or old.get('git') != kept or old.get('ref', 'HEAD') != ref else old.get('commit')
            here = os.path.join(modules, name)
            if commit and installed(here) == commit:
                folder = here
            else:
                folder = os.path.join(stage, name)
                commit = fetch(source, commit or ref, folder)
                ready[name] = folder
            if not os.path.isfile(os.path.join(folder, name + '.og')):
                raise Fail(f"{source} is not a package called '{name}': it has no {name}.og at its top")
            lock[name] = {'git': kept, 'ref': ref, 'commit': commit}
            for dep, its in read(folder)['dependencies'].items():
                queue.append((dep, its, source if path else root, name))
        for name in [*ready, *(n for n in data['lock'] if n not in lock)]:
            there = os.path.join(modules, name)
            if os.path.isdir(there) and installed(there) is None:
                raise Fail(f"{there} was not made by oxy, so it is left alone: move it away")
        for name in data['lock']:
            if name not in lock: delete(os.path.join(modules, name))
        for name, folder in ready.items():
            os.makedirs(modules, exist_ok=True)
            delete(os.path.join(modules, name))
            os.replace(folder, os.path.join(modules, name))
        data['lock'] = dict(sorted(lock.items()))
        with open(os.path.join(root, MANIFEST), 'w', encoding='utf-8', newline='\n') as f:
            json.dump(data, f, indent=2); f.write('\n')
        return ready
    finally: delete(stage)

def add(root, url, ref):
    if url.startswith('-') or (ref or '').startswith('-'): raise Fail(USAGE)
    data = read(root)
    path = local('.', url)
    look = tempfile.mkdtemp(prefix='oxy-')
    try:   # the package names itself in its oxy.json, or is named after its repository
        fetch(path or url, ref or 'HEAD', os.path.join(look, 'p'))
        name = read(os.path.join(look, 'p')).get('name') or re.sub(r'\.git$', '', re.split(r'[/\\:]', (path or url).rstrip('/\\'))[-1])
    finally: delete(look)
    name = str(name).replace('-', '_')
    check_name(name)
    if os.path.isfile(os.path.join(root, name + '.og')): raise Fail(f"{name}.og in your project would hide this package: rename that file first")
    spec = {'git': os.path.relpath(path, root).replace(os.sep, '/') if path else url}
    if ref: spec['ref'] = ref
    data['dependencies'][name] = spec
    sync(root, data, {name})
    print(f'added {name} at {data["lock"][name]["commit"][:10]}\nuse it with:  import "{name}"')

def command(args):
    cmd, rest = args[0], args[1:]
    try:
        root = find_root('.')
        if cmd == 'add':
            ref = None
            if len(rest) == 3 and rest[1] == '--ref': ref, rest = rest[2], rest[:1]
            if len(rest) != 1: raise Fail(USAGE)
            return add(root or os.getcwd(), rest[0], ref)
        if len(rest) > (0 if cmd == 'install' else 1) or (cmd == 'remove' and not rest): raise Fail(USAGE)
        if not root: raise Fail("there is no oxy.json here or above: start with  oxy add <git url>")
        data = read(root)
        if cmd == 'install':
            got = sync(root, data)
            print(f"{len(data['lock'])} package(s) ready, {len(got)} fetched")
        elif cmd == 'update':
            if rest and rest[0] not in data['lock']: raise Fail(f"'{rest[0]}' is not a package of this project")
            before = {n: s.get('commit') for n, s in data['lock'].items()}
            sync(root, data, set(rest) if rest else True)
            changed = [n for n, s in data['lock'].items() if before.get(n) != s['commit']]
            print("updated " + ", ".join(changed) if changed else "everything is up to date")
        else:
            if data['dependencies'].pop(rest[0], None) is None: raise Fail(f"'{rest[0]}' is not in \"dependencies\"")
            sync(root, data)
            print(f"removed {rest[0]}" + (" (still used by another package)" if rest[0] in data['lock'] else ""))
    except (Fail, OSError) as x: sys.exit(f"oxy: {x}")
