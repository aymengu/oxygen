# Oxygen for VS Code

Syntax highlighting, bracket matching, comment toggling, indentation and compile errors for `.og` files.

Errors appear when a file is opened or saved, not while typing. They come from `oxy check`, so the `oxy` command must be installed (see the main README). To use a clone instead, add this to your user settings:

    "oxygen.command": ["python3", "/path/to/oxygen/oxy"]

To install, copy this folder into your VS Code extensions folder and restart VS Code:

    # macOS and Linux
    cp -r editors/vscode ~/.vscode/extensions/oxygen-language

    # Windows (PowerShell)
    Copy-Item -Recurse editors\vscode $env:USERPROFILE\.vscode\extensions\oxygen-language
