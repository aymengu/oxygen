// Errors while typing, completion, hover and go to definition, from `oxy lsp`. A small client of its own, so nothing has to be installed with npm.
const vscode = require('vscode');
const { spawn } = require('child_process');
const os = require('os');

let server = null;

function activate(context) {
    const diagnostics = vscode.languages.createDiagnosticCollection('oxygen');
    const waiting = new Map();   // request number -> where its answer goes
    let number = 0, buffer = Buffer.alloc(0), stopped = false, errors = '';

    // not run in the file's folder: Windows would start an oxy.exe found there
    const [program, ...args] = vscode.workspace.getConfiguration('oxygen').get('command');
    const child = server = spawn(program, [...args, 'lsp'], { cwd: os.homedir() });

    function send(message) {
        if (stopped) return;
        const body = Buffer.from(JSON.stringify({ jsonrpc: '2.0', ...message }));
        child.stdin.write(`Content-Length: ${body.length}\r\n\r\n`);
        child.stdin.write(body);
    }
    const notify = (method, params) => send({ method, params });
    const request = (method, params) => new Promise(resolve => {
        if (stopped) return resolve(null);
        waiting.set(++number, resolve);
        send({ id: number, method, params });
    });

    function receive(message) {
        if (message.method === 'textDocument/publishDiagnostics') {
            const list = message.params.diagnostics.map(d => {
                const { start, end } = d.range;
                const found = new vscode.Diagnostic(new vscode.Range(start.line, start.character, end.line, end.character),
                    d.message, vscode.DiagnosticSeverity.Error);
                found.source = 'oxy';
                return found;
            });
            diagnostics.set(vscode.Uri.parse(message.params.uri), list);
        } else if (waiting.has(message.id)) {
            waiting.get(message.id)(message.result);
            waiting.delete(message.id);
        }
    }

    child.stdout.on('data', data => {
        buffer = Buffer.concat([buffer, data]);
        for (;;) {
            const head = buffer.indexOf('\r\n\r\n');
            if (head < 0) return;
            const size = /Content-Length: (\d+)/i.exec(buffer.slice(0, head).toString());
            const end = head + 4 + (size ? Number(size[1]) : 0);
            if (buffer.length < end) return;
            const body = buffer.slice(head + 4, end).toString();
            buffer = buffer.slice(end);
            if (size) receive(JSON.parse(body));
        }
    });
    child.stderr.on('data', data => { errors = (errors + data).slice(-2000); });
    child.stdin.on('error', () => {});   // it ended; 'close' says so
    function gone(why) {
        if (stopped) return;
        stopped = true;
        diagnostics.clear();
        waiting.forEach(resolve => resolve(null));
        waiting.clear();
        vscode.window.showWarningMessage(`Oxygen: the language server stopped. Set "oxygen.command". ${why}`);
    }
    child.on('error', failure => gone(failure.message));
    child.on('close', () => gone(errors));

    const ours = document => document.languageId === 'oxygen' && document.uri.scheme === 'file';
    const id = document => ({ uri: document.uri.toString() });
    const open = document => {
        if (ours(document)) notify('textDocument/didOpen', { textDocument: { ...id(document), languageId: 'oxygen', version: document.version, text: document.getText() } });
    };

    request('initialize', { processId: process.pid, rootUri: null, capabilities: {} });
    notify('initialized', {});
    const at = (document, position) => ({ textDocument: id(document), position: { line: position.line, character: position.character } });
    context.subscriptions.push(
        diagnostics,
        vscode.languages.registerHoverProvider({ language: 'oxygen', scheme: 'file' }, {
            async provideHover(document, position) {
                const found = await request('textDocument/hover', at(document, position));
                return found ? new vscode.Hover(new vscode.MarkdownString(found.contents.value)) : null;
            },
        }),
        vscode.languages.registerDefinitionProvider({ language: 'oxygen', scheme: 'file' }, {
            async provideDefinition(document, position) {
                const found = await request('textDocument/definition', at(document, position));
                if (!found) return null;
                const { start, end } = found.range;
                return new vscode.Location(vscode.Uri.parse(found.uri), new vscode.Range(start.line, start.character, end.line, end.character));
            },
        }),
        vscode.workspace.onDidOpenTextDocument(open),
        vscode.workspace.onDidChangeTextDocument(({ document }) => {
            if (ours(document)) notify('textDocument/didChange', { textDocument: { ...id(document), version: document.version }, contentChanges: [{ text: document.getText() }] });
        }),
        vscode.workspace.onDidSaveTextDocument(document => { if (ours(document)) notify('textDocument/didSave', { textDocument: id(document) }); }),
        vscode.workspace.onDidCloseTextDocument(document => { if (ours(document)) notify('textDocument/didClose', { textDocument: id(document) }); }),
        vscode.languages.registerCompletionItemProvider({ language: 'oxygen', scheme: 'file' }, {
            async provideCompletionItems(document, position) {
                const found = await request('textDocument/completion', at(document, position));
                return (found || []).map(i => {
                    const item = new vscode.CompletionItem(i.label, i.kind - 1);   // the editor counts kinds from 0
                    item.detail = i.detail;
                    return item;
                });
            },
        }, '.'),
        { dispose: deactivate });
    vscode.workspace.textDocuments.forEach(open);
}

function deactivate() {
    if (!server) return;
    const child = server;
    server = null;
    child.removeAllListeners('close');
    child.stdin.end();   // the server ends when its input does
}

module.exports = { activate, deactivate };
