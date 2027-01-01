// Runs the VS Code extension against a stand-in for the editor, with the real compiler.
const Module = require('module');
const fs = require('fs'), os = require('os'), path = require('path');
const root = path.join(__dirname, '..');
const python = process.argv[2] || 'python3';

const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'oxy ext '));
const write = (name, text) => { const p = path.join(folder, name); fs.writeFileSync(p, text); return p; };
const main = write('main.og', 'import "lib"\nfn main() { print(lib.f()) }\n');
const lib = write('lib.og', 'fn f() -> int { return "é" }\n');

const doc = file => ({ languageId: 'oxygen', uri: { scheme: 'file', fsPath: file },
    get lineCount() { return fs.readFileSync(file, 'utf8').split('\n').length; },
    lineAt: i => ({ text: fs.readFileSync(file, 'utf8').split('\n')[i] }) });
const documents = [doc(main)], events = {};
let published = new Map(), done = () => {};
const on = name => f => { events[name] = f; return { dispose() {} }; };
const vscode = {
    workspace: { textDocuments: documents, getConfiguration: () => ({ get: () => [python, path.join(root, 'oxy')] }),
        onDidOpenTextDocument: on('open'), onDidSaveTextDocument: on('save'), onDidCloseTextDocument: on('close') },
    languages: { createDiagnosticCollection: () => ({ clear: () => { published.clear(); setImmediate(done); },
        set: (uri, list) => published.set(uri.fsPath, list), dispose: () => published.clear() }) },
    window: { showWarningMessage: m => fail(m) }, Uri: { file: p => ({ fsPath: p }) }, DiagnosticSeverity: { Error: 0 },
    Range: class { constructor(a, b, c, d) { this.at = [a, b, c, d]; } },
    Diagnostic: class { constructor(range, message) { this.range = range; this.message = message; } },
};
const load = Module._load;
Module._load = (name, ...rest) => name === 'vscode' ? vscode : load(name, ...rest);

function fail(why) { console.log('FAIL editor errors: ' + why); process.exit(1); }
const next = () => new Promise(r => { done = r; setTimeout(() => fail('no answer'), 30000).unref(); });

(async () => {
    const extension = require(path.join(root, 'editors', 'vscode', 'extension.js'));
    let answer = next();
    extension.activate({ subscriptions: [] });
    documents.push(doc(lib));   // open too, so the whole line can be marked
    await answer;
    const found = published.get(lib);
    if (!found || found.length !== 1 || found[0].message !== 'return: expected int, got str' || found[0].range.at.join() !== '0,23,0,28')
        fail('wrong diagnostics ' + JSON.stringify([...published]));
    write('lib.og', 'fn f() -> int { return 1 }\n');
    answer = next();
    events.save(doc(lib));   // saving the imported file checks the open file that showed its error
    await answer;
    if (published.size) fail('the error stayed after it was fixed');
    fs.rmSync(folder, { recursive: true, force: true });
    console.log('PASS editor errors');
    process.exit(0);   // a check still waiting would find the folder gone and report a failure
})();
