// Shows compile errors in the editor: runs `oxy check` when an .og file is opened or saved.
const vscode = require('vscode');
const { execFile } = require('child_process');
const os = require('os');
const path = require('path');

const ERROR = /^(.+?):(\d+)(?::(\d+))?: error: (.*)$/;

// oxy's error output as [{file, line, column, message}], counting from 0; column is null when not given.
function parse(output) {
    const found = [];
    for (const text of output.split(/\r?\n/)) {
        const m = ERROR.exec(text);
        if (m) found.push({ file: m[1], line: Number(m[2]) - 1, column: m[3] ? Number(m[3]) - 1 : null, message: m[4] });
    }
    return found;
}

function activate(context) {
    const shown = new Map();    // checked file -> its diagnostics, which may include files it imports
    const latest = new Map();   // checked file -> number of its newest check
    let warned = false;

    function forget(file) {
        latest.delete(file);
        const old = shown.get(file);
        if (old) { old.dispose(); shown.delete(file); }
    }

    function check(document) {
        if (document.languageId !== 'oxygen' || document.uri.scheme !== 'file') return;
        const file = document.uri.fsPath;
        const number = (latest.get(file) || 0) + 1;
        latest.set(file, number);
        const [program, ...args] = vscode.workspace.getConfiguration('oxygen').get('command');
        // not run in the file's folder: Windows would start an oxy.exe found there
        execFile(program, [...args, 'check', file], { cwd: os.homedir(), timeout: 20000 }, (failure, stdout, stderr) => {
            if (latest.get(file) !== number) return;   // saved again or closed meanwhile
            const errors = parse(stderr);
            if (failure && !errors.length) {
                if (!warned) vscode.window.showWarningMessage(`Oxygen: could not check the file. Set "oxygen.command". ${stderr || failure.message}`);
                warned = true;
                return;
            }
            const byFile = new Map();
            for (const e of errors) {
                const target = path.resolve(path.dirname(file), e.file);
                const open = vscode.workspace.textDocuments.find(d => d.uri.fsPath === target);
                let from = 0, to = 1000;
                if (open && e.line < open.lineCount) {
                    const text = open.lineAt(e.line).text;
                    from = text.length - text.trimStart().length;
                    to = text.length;
                }
                // oxy counts characters, the editor counts UTF-16 units; they differ only after emoji and the like
                if (e.column !== null) from = open && e.line < open.lineCount ? Array.from(open.lineAt(e.line).text).slice(0, e.column).join('').length : e.column;
                const range = new vscode.Range(e.line, from, e.line, Math.max(to, from + 1));
                if (!byFile.has(target)) byFile.set(target, []);
                byFile.get(target).push(new vscode.Diagnostic(range, e.message, vscode.DiagnosticSeverity.Error));
            }
            if (!shown.has(file)) shown.set(file, vscode.languages.createDiagnosticCollection('oxygen'));
            shown.get(file).clear();
            for (const [target, list] of byFile) shown.get(file).set(vscode.Uri.file(target), list);
        });
    }

    context.subscriptions.push(
        vscode.workspace.onDidOpenTextDocument(check),
        vscode.workspace.onDidSaveTextDocument(document => {
            check(document);
            // files whose errors may come from the one just saved
            for (const other of vscode.workspace.textDocuments)
                if (other !== document && shown.has(other.uri.fsPath)) check(other);
        }),
        vscode.workspace.onDidCloseTextDocument(document => forget(document.uri.fsPath)),
        { dispose: () => [...shown.keys()].forEach(forget) });
    vscode.workspace.textDocuments.forEach(check);
}

module.exports = { activate, parse };
