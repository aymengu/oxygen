// Runs the VS Code extension against a stand-in for the editor, with the real language server.
const Module = require('module');
const fs = require('fs'), os = require('os'), path = require('path');
const { pathToFileURL } = require('url');
const root = path.join(__dirname, '..');
const python = process.argv[2] || 'python3';

const folder = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'oxy ext ')));
const main = path.join(folder, 'main.og');
let text = 'fn main() { print(nope) }\n';
fs.writeFileSync(main, text);

const uri = pathToFileURL(main).toString();
const document = { languageId: 'oxygen', version: 1, uri: { scheme: 'file', fsPath: main, toString: () => uri }, getText: () => text };
const events = {}, published = new Map(), subscriptions = [];
let provider = null, hover = null, definition = null, done = () => {};
const on = name => f => { events[name] = f; return { dispose() {} }; };
const vscode = {
    workspace: { textDocuments: [document], getConfiguration: () => ({ get: () => [python, path.join(root, 'oxy')] }),
        onDidOpenTextDocument: on('open'), onDidChangeTextDocument: on('change'), onDidSaveTextDocument: on('save'), onDidCloseTextDocument: on('close') },
    languages: { createDiagnosticCollection: () => ({ set: (u, list) => { published.set(u, list); done(); }, clear: () => published.clear(), dispose() {} }),
        registerCompletionItemProvider: (_, p) => { provider = p; return { dispose() {} }; },
        registerHoverProvider: (_, p) => { hover = p; return { dispose() {} }; },
        registerDefinitionProvider: (_, p) => { definition = p; return { dispose() {} }; } },
    Hover: class { constructor(text) { this.text = text; } }, MarkdownString: class { constructor(value) { this.value = value; } },
    Location: class { constructor(uri, range) { this.uri = uri; this.range = range; } },
    window: { showWarningMessage: m => fail(m) }, Uri: { parse: s => s }, DiagnosticSeverity: { Error: 0 },
    Range: class { constructor(a, b, c, d) { this.at = [a, b, c, d]; } },
    Diagnostic: class { constructor(range, message) { this.range = range; this.message = message; } },
    CompletionItem: class { constructor(label, kind) { this.label = label; this.kind = kind; } },
};
const load = Module._load;
Module._load = (name, ...rest) => name === 'vscode' ? vscode : load(name, ...rest);

function fail(why) { console.log('FAIL editor errors: ' + why); process.exit(1); }
const next = () => new Promise(r => { const t = setTimeout(() => fail('no answer'), 30000); done = () => { clearTimeout(t); r(); }; });

(async () => {
    const extension = require(path.join(root, 'editors', 'vscode', 'extension.js'));
    let answer = next();
    extension.activate({ subscriptions });
    await answer;
    const found = published.get(uri);
    if (!found || found.length !== 1 || found[0].message !== "unknown variable 'nope'" || found[0].range.at[1] !== 18)
        fail('wrong diagnostics ' + JSON.stringify([...published]));
    text = 'fn main() { pri }\n';
    events.change({ document });
    const items = await provider.provideCompletionItems(document, { line: 0, character: 15 });
    if (!items.some(i => i.label === 'print' && i.kind === 2)) fail('no completion for print');
    text = 'fn main() { print(1) }\n';
    answer = next();
    events.change({ document });   // not saved: the error goes while typing
    await answer;
    if (published.get(uri).length) fail('the error stayed after it was fixed');
    const shown = await hover.provideHover(document, { line: 0, character: 4 });
    if (!shown || !shown.text.value.includes('fn main()')) fail('no hover for main');
    const place = await definition.provideDefinition(document, { line: 0, character: 4 });
    if (!place || place.uri !== uri || place.range.at.join() !== '0,3,0,7') fail('wrong definition ' + JSON.stringify(place));
    extension.deactivate();
    fs.rmSync(folder, { recursive: true, force: true });
    console.log('PASS editor errors');
    process.exit(0);   // a check still waiting would find the folder gone and report a failure
})();
