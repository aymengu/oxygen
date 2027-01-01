# Oxygen for VS Code

Syntax highlighting, bracket matching, comment toggling, indentation, errors while you type, completion, hover and go to definition for `.og` files.

These come from `oxy lsp`, so the `oxy` command must be installed (see the main README). To use a clone instead, add this to your user settings:

    "oxygen.command": ["python3", "/path/to/oxygen/oxy"]

To install, copy this folder into your VS Code extensions folder and restart VS Code:

    # macOS and Linux
    cp -r editors/vscode ~/.vscode/extensions/oxygen-language

    # Windows (PowerShell)
    Copy-Item -Recurse editors\vscode $env:USERPROFILE\.vscode\extensions\oxygen-language

## Other editors
`oxy lsp` speaks the Language Server Protocol on standard input and output, so any editor with an LSP client can use it. For Neovim:

    vim.filetype.add({ extension = { og = 'oxygen' } })
    vim.api.nvim_create_autocmd('FileType', { pattern = 'oxygen', callback = function()
      vim.lsp.start({ name = 'oxy', cmd = { 'oxy', 'lsp' }, root_dir = vim.fn.getcwd() })
    end })

Tried with Neovim 0.9.5 on Linux.

## Limits
- Completion goes by the text, not by full type checking: after a dot it knows a value's fields only when its type is written or it is built by name, as in `let p = Point(1, 2)`.
- As with `oxy check`, a syntax error is reported alone, and type errors one per function.
- Hover and go to definition cover your own functions, types, constants, variables, fields and imports, not built-ins. Like completion, they go by the text.
- No rename yet.
