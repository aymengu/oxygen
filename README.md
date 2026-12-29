# Oxygen v0.4

## Native build with a window UI (Windows)
`oxy` compiles to a native .exe through C. It needs Python and clang, gcc or zig.

    pip install ziglang
    $env:OXY_CC = "python -m ziglang cc"
    python oxy build examples\snake_ui.og
    .\examples\snake_ui.exe

## Lists and changeable parameters (`oxy` only)
    var xs: [int] = [1, 2]
    push(xs, 3)
    let last = pop(xs)          // len(xs), xs[i] work too

    fn add_one(var n: int) { n += 1 }   // the caller's variable changes

- A list is freed when its variable goes out of scope. Lists cannot yet be copied, returned, or stored in structs or arrays.
- A variable passed to a `var` parameter cannot also appear in another argument of the same call.
- `python tests/lang.py` runs their tests (needs gcc with sanitizers).

UI built-ins (Windows only, drawn with the system's GDI):
- `window(title, width, height)`, `running()` (false once closed)
- `rect(x, y, w, h, color)`, `text(x, y, str or int, color)`, `show()`
- `key()` reads the window's keys (1-4 arrows, else the character) and `sleep(ms)` keeps it responsive
- colors are numbers such as `0xFF8800`

`oxyc` below is the bytecode VM compiler. It does not support lists, `var` parameters or the UI built-ins.

## Bytecode VM
`oxyc` is the native compiler. It compiles `.og` source to Oxygen bytecode and runs it on its own VM. Running Oxygen programs needs no Python and no C compiler.

    make                                # build oxyc (gcc or clang, once)
    ./oxyc run examples/snake.og        # compile and run
    ./oxyc build examples/snake.og      # write examples/snake.ogb
    ./oxyc run examples/snake.ogb       # run bytecode
    ./oxyc check file.og                # type check only
    ./oxyc dis file.og                  # show the bytecode
    make test                           # tests, including scripted snake games (needs Python 3.9+, Linux/macOS)

On Windows use the included `oxyc.exe`, or build with `gcc -std=gnu11 -O2 src/*.c -o oxyc.exe`. MSVC is not supported.

`OXY_THREADS` sets the thread count for `parallel for`. `OXY_SEED` makes `random()` repeatable.

## Layout
- `src/parse.c`: lexer and parser
- `src/compile.c`: type checker and bytecode generator (register based)
- `src/module.c`: `.ogb` files, verifier, disassembler
- `src/vm.c`: interpreter, threads, terminal runtime

The older Python-to-C compiler `oxy` is still here. It needs clang, gcc or zig, and its binaries run faster (about 4x on `examples/primes.og`).

## Language
- Types: int (64-bit), float, bool, str (literals only), struct, [type; size]
- `let` is fixed, `var` can change; no shadowing
- `fn name(a: int) -> int { }`, `if / else if / else`, `while`, `for i in 0..n`, `break`, `continue`
- `and`, `or`, `not`; `[1, 2, 3]`, `[0; 100]`, `Point(1.0, 2.0)`
- Built-ins: print, write, len, int, float, sqrt, key, sleep, random, clear, home
- Structs and arrays are copied on assignment and when passed to functions

## Not yet
Heap memory, growable lists, string operations, modules, mutable parameters, general threads.

`parallel for i in 0..n sum total { total += work(i) }` uses all cores. The compiler rejects other writes to outer variables.
