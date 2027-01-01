# Oxygen v0.4

Oxygen compiles to a native executable through C. There is no VM.

**New here?** Read the [tutorial](docs/TUTORIAL.md), then keep the [library reference](docs/REFERENCE.md) at hand. The tests run the tutorial's examples.

## Is it ready?
**Early alpha: usable for small and medium programs by someone who accepts change, not for production.** As a rough judgement, about 6.6 out of 10 for general use by other coders. Updated 2027-01-01.

What changed last, from testing as a new user: a program with its own `get`, `add`, `count` or similar function can again use the built-in of that name on maps, sets and lists, and `check` is 2 to 3.5 times faster on large programs with many enum variants ([Large programs](#large-programs)). Optimised builds are as slow as before. The score goes from 6.5 to 6.6: both are real annoyances gone, but the larger blockers below remain.

In this round, small programs (structs, maps, closures, generics, enums, two files) behaved as documented, and an ownership-heavy one ran clean under AddressSanitizer. What a new user still runs into: no tuple types, and functions cannot be put in a list or map.

The biggest blockers:
- The repository is private, so only people given access can get it.
- No one outside the project has tried the language yet.
- Large programs build slowly with optimisation (a minute at 45,000 lines), because they become one C file ([plan](../../issues/194)).
- No networking of its own, no central place to find packages (the [package manager](#packages) was only tried against local repositories), and none published.
- Functions can be kept in struct fields but not yet in lists, maps or return values ([plan](../../issues/165)), and there are no traits ([plan](../../issues/209)).
- A map cannot hold maps, and a variant cannot hold a map: put the inner map in a struct.
- The [language server](#editors) is basic: no rename. It was tried in Neovim 0.9.5; the VS Code extension only against a stand-in for the editor.

See the [roadmap to 1.0](#roadmap-to-10) for what is left.

Writing a 400-line game ([examples/neon_rush.og](examples/neon_rush.og)) found gaps that are now fixed: character literals, `%` on floats, `clamp`, checked field names in constructors, `triangle` and default field values. Loops that change items and `match` arms with several variants have been added since; window programs are still Windows only.

Speed, checked 2027-01-01 with gcc 13.3 and rustc on a two-core cloud VM, on six small programs: run time is level with or ahead of Rust on all six. Against C and C++ it is level, or within 3 ms, on `primes`, `loop`, `calls`, `arrays` and `lists`, and clearly behind on `structs` (14 ms against 8 ms, [#76](https://github.com/aymengu/oxygen/issues/76)). It compiled these programs faster than C++, but slower than C. [Large programs](#large-programs) build slowly.

| Good for today | Missing or weak |
|---|---|
| Learning, scripts, command-line tools, puzzles, small terminal games | No traits, and functions can be stored in struct fields only, and closures cannot change what they capture; the built-in file functions do not return `Result` yet |
| Checked indexing, overflow and divide-by-zero | Packages are new: git only, no registry; calls into C need a small C helper for byte buffers and out parameters |
| Native executables, run time often close to C (see `bench/`) | No networking of its own (call `curl` with `run`) or general threads (only `parallel for`) |
| Clear compile errors shown while you type, completion, hover and go to definition | The language server is basic; so is debugging (gdb, C-style names) |
| Test cases, sanitizer tests and a compiler fuzzer | Automatic tests cover Linux only |
| | Window UI is Windows only; the language can still change |

Oxygen is not yet better than C, C++, Rust or Python overall. It aims to be simpler than Rust and safer than C for small programs.

Building needs Python 3.8 or newer and clang, gcc or zig. The built program needs neither.

To get an `oxy` command without keeping a clone (your git needs access to this repository):

    pip install git+https://github.com/aymengu/oxygen
    oxy run program.og

From a clone, without installing:

    python oxy run examples/primes.og      # compile and run
    python oxy build examples/snake.og     # write an executable
    python oxy check file.og               # type check only, also for a file with no main
    python oxy c file.og                   # show the generated C
    python oxy run file.og --quick         # build sooner, run slower (also build and test)
    python oxy test file.og                # run its test_ functions
    python oxy fmt file.og                 # fix its indentation
    python oxy build file.og --debug       # for gdb: see Debugging
    python oxy run file.og --trace         # a panic also lists the calls that led to it
    oxy add <git url>                      # use a library: see Packages

On Windows, without a C compiler:

    pip install ziglang
    $env:OXY_CC = "python -m ziglang cc"
    python oxy build examples\snake_ui.og
    .\examples\snake_ui.exe

`parallel for` needs a compiler with OpenMP, such as gcc. zig does not include it, so with zig these loops run on one core and `oxy` prints a warning.

`oxy run` keeps the compiled program, so running it again without changes skips the C compiler. On one Linux machine with gcc (median of 7) `tests/cases/maps.og` went from 0.33 s to 0.04 s. The last 50 programs are kept in `~/.cache/oxygen` (`%LOCALAPPDATA%\oxygen` on Windows); set `OXY_NO_CACHE=1` to turn this off. Programs that call C, and `--native` builds, are compiled every time.

`OMP_NUM_THREADS` sets the thread count for `parallel for`. `OXY_SEED` makes `random()` repeatable. Recursion that runs out of stack stops with `panic: stack overflow`.

## Large programs
Checked 2027-01-01 on a two-core cloud VM with gcc 13.3, on generated programs made of many small structs and functions:

| Lines | `check` | `run --quick` | `run` |
|---|---|---|---|
| 4,500 | 0.7 s | 1.9 s | 8.7 s |
| 15,000 | 2.3 s | 6.3 s | 21 s (31 s before) |
| 45,000 | 7.1 s | 19 s | 65 s (127 s before) |

`check` became faster after that table was measured (2027-01-01, one core, Python 3.12, best of 3, a different generated program): 4,500 lines 0.86 s to 0.77 s, 13,500 lines 2.85 s to 2.22 s, 45,000 lines 9.67 s to 2.93 s.

Checking large programs with many enum variants became faster still (2027-01-01, one core, Python 3.12, median of 3, a generated project with one file per 20 structs, enums and functions, same C output):

| Lines | `check` before | `check` now |
|---|---|---|
| 26,700 | 5.1 s | 2.2 s |
| 53,500 | 15.2 s | 4.3 s |

On the 26,700-line project, `run --quick` took about 11 s and `build` 46 s before this change.

Older measurements:
A project of 21 files and 8,144 lines, on two cores with gcc: `check` 0.7 s, `run --quick` 3.0 s, `run` 8.1 s (2027-01-01).

Checked 2027-01-01 on a one-core cloud VM with gcc 13.3, using a generated program of 2,000 structs and 2,000 functions (18,000 lines):

| Step | Time |
|---|---|
| `oxy check` | 1.6 s |
| `oxy run` (optimised) | about 25 s |
| `oxy run --quick` | about 6 s |

Almost all of the build time is the C compiler, because the whole program becomes one C file ([plan](../../issues/194)). With gcc and more than one core, a large program is built on all of them (`-flto`): a 20,000-line program with 2,000 functions took 28 s before and 20 s now on two cores. clang cannot, so on Linux `oxy` uses gcc for a large program when both are installed and `OXY_CC` is not set. When a program becomes more than 2.5 million characters of C (roughly 7,000 to 10,000 lines of Oxygen), `run` optimises less (`-O1`) so that it starts sooner; `build` always optimises fully. Use `check` while editing and `--quick` while trying things out. Splitting a program into files costs nothing extra in `check`: 200 files with 6,400 functions take 0.7 s. An `else if` chain of 3,000 branches and a sum of 5,000 parts work; much longer ones are rejected as nested too deeply. Long tables written in the code are fast to build when every item is a literal: numbers, bools, strs, structs made only of those, and map pairs. With 5,000 items, build and run took 0.22 s for strs (before: 11 s), 0.38 s for structs (17 s) and 0.35 s for a map (9 s). A table that holds variables, calls or lists is still slow to build.

## Example programs
    python oxy build examples/fuzzy.og      # then:  ./fuzzy [folder]     type to filter, Enter picks, Esc quits
    python oxy build examples/neon_rush.og  # Windows: a 3D runner in a window
    python oxy build examples/render.og     # then:  ./render [model.obj]     q quits
    ./render --ppm frame.ppm model.obj      # one 640 x 480 frame as an image

`fuzzy -q words folder` prints the ten best matches without the screen. `render` draws a spinning torus or a Wavefront OBJ model with a depth buffer and flat lighting. Both were tried on Linux only.

## Editors
`oxy lsp` is a language server: it marks errors while you type, unsaved changes and imported files included, completes names, fields, methods and imported names, shows a declaration on hover and goes to it. For VS Code, [editors/vscode](editors/vscode/README.md) uses it and adds syntax highlighting. That page also has a setup for Neovim, and lists the limits.

## Language
- Types: int (64-bit), float, bool, str (immutable; join with `+` or `+=`, `len`, `==`, `!=`, `s[i]` for the byte value, and `s[a..b]` for a slice without copying), struct, [type; size], lists [type]
- `let` is fixed, `var` can change; no shadowing
- A whole number written where a float is expected is a float: `let x: float = 1`, `p.x += 1`, `x > 0`, `sqrt(16)`. This is only for numbers written in the code; an int variable needs `float(x)`, and `1 / 2` on its own is still int division
- `fn name(a: int) -> int { }`, `if / else if / else`, `while`, `for i in 0..n`, `for i in 10..0 step -1` (the end is never included; without `step -1` a range that goes down is empty), `for x in xs` (list or array; `x` is read-only and `xs` cannot change inside), `for var x in xs` to change the items ([below](#changing-items-in-a-loop)), `for c in text` (each character as a str, keeping accented letters and other multi-byte UTF-8 characters whole; it reads the text as it was when the loop began), `break`, `continue`
- `for i, x in xs` also gives the position (from 0; for a str, the byte position), and `for name, age in ages` gives each key of a map with its value
- A function that ends in `while true` with no `break` needs no `return` after it
- Floats may use exponents: `1e9`, `2.5e-3`
- `'a'` is the number of one ASCII character, the same value as `s[i]`, so write `s[0] == 'a'` or `k == 'q'`; `'\n'`, `'\t'`, `'\''` and `'\\'` work too
- `%` works on floats as on ints: the result has the sign of the left side
- A field can have a default, `lives: int = 3`, and is then optional in the constructor. A default is a fixed value: a number, str, bool, constant, enum variant, struct, `[]` or `{}`
- A struct can be built with field names, `Point(x: 1.0, y: 2.0)`. The names are checked, in the declared order, so two values cannot be swapped by accident
- Ints may be written as `0xff` or `0b101`, and any number may use `_` to group digits: `1_000_000`
- String escapes: `\n`, `\t`, `\r`, `\"`, `\\`
- Bit operators on ints: `& | ^ ~ << >>` (and `&= |= ^= <<= >>=`). They bind tighter than comparisons, so `x & 1 == 0` means `(x & 1) == 0`. `<<` drops the bits that fall off, `>>` keeps the sign, and a shift outside 0 to 63 panics
- `if` can give a value: `let sign = if x < 0 { -1 } else if x > 0 { 1 } else { 0 }`. Each branch is one expression, `else` is required, and the value cannot be a list or map
- `match` can give a value too: `let word = match n { 0 { "zero" } 1, 2 { "few" } else { "many" } }`. Each arm is one expression, every case must be covered, and the value cannot be a list or map
- Two written lists can be joined: `[1, 2] + [3]` is the list `[1, 2, 3]`
- Comments are `// to the end of the line` or `/* over several lines */` (they do not nest)
- `x in xs` and `x not in xs` look in a list, an array, a str (for a part of it) or a map (for a key). Lists and arrays of any comparable type work, structs, enums and lists included: `Point(1, 2) in path`
- One statement per line, or separate them with `;`. After the `}` of an `if`, loop or `match` the next one may follow directly
- `and`, `or`, `not`; `[1, 2, 3]`, `[0; 100]`, `Point(1.0, 2.0)`
- Built-ins: print, write, len, str, env, int, is_int, split, float, is_float, sort, set, get, has, del, abs, min, max, clamp, find, join, trim, floor, ceil, round, pow, sqrt, input, eof, read_file, write_file, try_write_file, append_file, make_dir, remove_file, rename_file, list_dir, is_file, is_dir, exit, eprint, starts_with, ends_with, lower, upper, chr, try_read_file, args, unix_time, format_time, chars, sorted, reversed, unwrap_or, key, sleep, random, clear, home, push, pop
- Structs without lists, and arrays, are copied on assignment and when passed to functions
- `var xs = [1, 2]` is a fixed-size array, unless the code uses it as a list (`push`, `pop`, `insert`, `remove`, `+`, `+=`, or passing or returning it where a `[int]` is wanted) or its size is only known at run time, as in `[0; n]`, or its rows differ in length, as in `[[1, 2], [3]]`, or it is a `[x; n]` too big for the stack (over 1 MB), as in `[0; 5_000_000]`. Then it is a list, with no type to write. An empty `{}` is a map or set when the code below shows which: it is passed or returned as one, or something is stored with `m[key] = value`, `set` or `add`. An empty `[]` needs no type either when the code below shows it: it is passed or returned as a list, or a literal, f-string, struct, variant or function result is pushed to it. A pushed expression counts too, such as `squares.push(i * i)` or `names.push(p.name)` inside a loop
- Your own function, struct or constant may use a built-in's name (`key`, `show`, `text`, `split`), and then yours is used. A container built-in stays usable next to your function: with your own `get(bank, name)`, `m.get(key, 0)` on a map still means the built-in, because the first value is one your function cannot take. The same goes for `add`, `has`, `set`, `count`, `find`, `join`, `sum` and the like. Only `push`, `pop`, `print`, `len`, `str`, `int` and `float` are reserved

## Passing functions
A parameter can take a function. Pass one of your own functions by name:

    fn double(x: int) -> int { return x * 2 }

    fn map_all(xs: [int], f: fn(int) -> int) -> [int] {
        var out: [int] = []
        for x in xs { out.push(f(x)) }
        return out
    }

    map_all([1, 2, 3], double)       // [2, 4, 6]

The type is written `fn(int, str) -> bool`, or `fn(int)` when nothing is returned. It compiles to a C function pointer and a pointer to the captured values, with no allocation. A parameter of this type can be called or passed on. It cannot be returned or stored in a list or map.

A variable can hold one of your functions, so code can choose which to call:

    var op = add
    if minus { op = subtract }
    print(op(7, 3))

A `var` can be changed to another function of the same type. It can also hold a function parameter, but not an anonymous function or a built-in, and its type is not written. Code that keeps a function in a variable cannot run in a `parallel for`. The function passed cannot have `var` parameters, take a function, or return several values. Because it could print or change shared state, a function value cannot be called in a `parallel for`, and neither can a function that takes one.

Built-ins that take one value can be passed too: `int`, `float`, `str`, `len`, `upper`, `lower`, `trim`, `abs`, `is_int`, `is_float`, `floor`, `ceil`, `round` and `sqrt`.

    line.split(" ").map(int)     // "1 2" gives [1, 2]
    words.sort_by(len)

A function can also be written where it is passed, without a name:

    map_all([1, 2, 3], fn(x: int) -> int { return x * 10 })
    sort_by(people, fn(p: Person) -> int { return p.age })

It takes the same form as any other function, and its types may be left out, since the place it is passed to says what they are:

    filter(xs, fn(x) { return x > 10 })
    sort_by(people, fn(p) { return p.age })

A value is still returned with `return`. Write the result type when it is a list, map or a struct holding one. It can use the file's constants and functions, and **the variables around it**:

    let limit = 10
    filter(xs, fn(x: int) -> bool { return x > limit })
    sort_by(points, fn(p: Point) -> int { return abs(p.x - target) })

Numbers, bools, strs, arrays, function parameters, and structs and enums without lists or maps are captured **by copy** when the function is passed. Lists, maps, sets and values holding them are **borrowed**: nothing is copied. Either way the variable is read-only inside (`total += x` or `seen.add(x)` is an error, so return a value instead). A call cannot also change a variable that its anonymous function uses. Nothing is allocated. It cannot use the type parameters of a generic function in its own signature, and it can only be written as an argument of a parameter of function type, or as the key of `sort_by`.

A struct field can hold one of your functions, which is how to keep handlers or a choice of strategy:

    struct Command { name: str, action: fn(int) -> int }

    let c = Command("double", double)
    print(c.action(21))              // 42

A field takes the name of your own function, another function field, or a `let` that holds one of these. It does not take a parameter, a `var`, an anonymous function, or a value chosen by `if` or `match`, because those may use variables that are gone by the time it is called. To call one, the struct must be in a variable, field or item, as in `c.action(21)` or `cmds[0].action(21)`; for the result of a call, store it first. A field cannot be named like a built-in, or like one of your functions if you call it this way. For now its function cannot take or return that same struct, and a generic struct cannot have function fields. Structs holding one cannot be printed or compared, and stored functions cannot be called in a `parallel for`.

## Working with lists
A fixed array can be passed to a parameter that only reads a list, such as a row of `[[1, 2], [3, 4]]`. Nothing is copied. A `var` parameter still needs a real list.

    let big = xs.filter(fn(x: int) -> bool { return x > 10 })
    let labels = xs.map(fn(x: int) -> str { return f"#{x}" })
    print(xs.any(is_even), xs.all(is_even), xs.count(is_even))
    print(repeat("-", 20))              // or "-".repeat(20)

`min_by(xs, key)` and `max_by(xs, key)` give the first item with the smallest or largest key (an int, float or str), as in `jobs.min_by(fn(j) { return j.cost })`; they panic on an empty list.

`map`, `filter`, `any`, `all` and `count` take a list or array and a function, named or anonymous. `map` and `filter` return a new list, and `any` and `all` stop at the first answer. `filter` copies what it keeps, so it cannot take items that hold lists or maps. `repeat(s, n)` joins `n` copies of a str (none when `n` is 0 or less). They are written in Oxygen and compiled only into programs that call them; your own function with one of these names is used instead. Like any function that takes a function, the first five cannot be called in a `parallel for`.

## Generic functions
A function can work on any type. Name the type parameters in `[ ]`:

    fn filter[T](xs: [T], keep: fn(T) -> bool) -> [T] {
        var out: [T] = []
        for x in xs { if keep(x) { out.push(x) } }
        return out
    }

    filter(people, adult)        // T is worked out from the arguments

One copy is compiled for each set of types, so there is no run-time cost and nothing to declare about `T`. Each copy is type checked like ordinary code: `a + b` works for int, float and str, and a call with a bool is an error that says `in add with T = bool`. The ownership rules apply to each copy too, so `return xs[0]` is an error when the items are lists.

Every type parameter must appear in a parameter, and a generic function that is never called is not type checked. A generic function cannot itself be passed as a function value or to `sort_by`.

## Generic structs
A struct can have type parameters too:

    struct Stack[T] { items: [T] }

    fn push_on[T](var s: Stack[T], x: T) { s.items.push(x) }

    var s: Stack[str] = Stack([])      // an empty one needs the type
    s.push_on("a")
    let p = Pair(1, "x")               // worked out from the values

The type is written `Stack[int]`. When a variable, parameter or return type gives it, the constructor uses that; otherwise it is worked out from the values. Each set of types becomes an ordinary struct, with the same copy and move rules. A generic struct that is never used is not type checked.

## Generic enums
An enum can have type parameters, which is how to say "maybe a value" or "a value or an error":

    // built in, so programs do not declare these two:
    // enum Option[T] { Some(T), None }
    // enum Result[T, E] { Ok(T), Err(E) }

    fn parse_age(s: str) -> Result[int, str] {
        if not is_int(s) { return Err(f"not a number: {s}") }
        return Ok(int(s))
    }

    match parse_age("x7") {
        Ok(n) { print(n) }
        Err(why) { eprint(why) }
    }

`Option` and `Result` are there in every file, imported ones too. A program that uses `Option`, `Some`, `None`, `Result`, `Ok` or `Err` for something of its own gets its own instead, and then the built-in one of that pair is not there. The type is written `Option[int]`. `Some(3)` works it out from the value. A variant that does not fix every type parameter, such as `None` or `Ok(1)`, needs the type from where it goes: a `let` or `var` with a type, a parameter, a return type, a field, a list of that type, or the left side of `==` (`x == None`). Each set of types becomes an ordinary enum, so there is no run-time cost. A generic enum in an imported file is used as `file.Name[int]`, with variants such as `file.Here(1)`. A variant can hold another enum, as in `Option[Color]`, `Result[int, ParseError]` or `Option[Option[int]]`, but not a map yet. `try` passes a failure on (below).

## A value or a fallback
`unwrap_or(x, fallback)` gives the value inside `Some` or `Ok`, and the fallback for `None` or `Err`: `find_name(7).unwrap_or("?")`. The fallback is worked out either way. When the value holds a list or map, use `match`.

## Passing errors on
`try` takes the value out of a `Result` or an `Option`. If it holds the failure instead, the current function returns that at once:

    fn add(a: str, b: str) -> Result[int, str] {
        return Ok(try number(a) + try number(b))
    }

    fn head(xs: [int]) -> Option[str] {
        let x = try first(xs)          // returns None from head when first() does
        return Some(str(x))
    }

The function must return the same enum: a `Result` with the same error type (the success type may differ), or an `Option`. So `main` cannot use `try`, and handles the result with `match`. `try` works on any generic enum of this shape: two variants, the first with one value (success), the second with one or none (failure). It applies to what follows it, so `try f() + 1` adds 1 to the value. It cannot be used in a parallel loop, and when the enum holds a list or map it must come straight from a call. There is no run-time cost beyond the check you would write by hand.

## Calling C
    extern "math.h" link "m" fn hypot(x: float, y: float) -> float
    extern "stdlib.h" fn atoi(s: str) -> int

    print(hypot(3, 4), atoi("12"))

`extern` names the C header and, after `link`, a library to link. The C compiler checks the declaration against the header when the program is built (`oxy check` does not), so a missing function or a pointer declared as an int stops the build. Values and results may be int, float, bool, str or a handle (below). C sizes can differ: an int passed to a C `int` is cut to 32 bits without a check.

A str is copied on the way in and on the way out, so C never holds an Oxygen string. A str with a zero byte, or a C function returning NULL where a str is expected, is a panic. Memory that a C function allocates for its result is not freed. A C function cannot be called in a `parallel for`. C code is outside Oxygen's checks: it can crash the program, and a function that keeps a pointer to a str it was given will break.

### Your own C files
A header next to the program can be named like any other, and `link` with a name ending in `.c` compiles that file into the program:

    extern "shim.h" link "shim.c" fn divide(a: int, b: int) -> int
    extern "shim.h" fn remainder_of_last() -> int

This is the way to reach what `extern` cannot declare yet: write a small C function that deals with the pointers, buffers or structs, and give Oxygen numbers, strs and handles. Both files must be in the program's folder. The `.c` file is built as C11, so define `_DEFAULT_SOURCE` at its top if it needs POSIX functions. An Oxygen `int` is `int64_t` and a `float` is `double`: use those types in the helper.

### C handles
Name a C type to hold objects that a library hands out:

    extern "stdio.h" type File = "FILE *"
    extern "stdio.h" fn fopen(path: str, mode: str) -> File
    extern "stdio.h" fn fclose(f: File) -> int

    let f = fopen("notes.txt", "r")
    if is_null(f) { return }
    fclose(f)

A handle can be copied, compared, and stored in structs and lists. It cannot be printed. Passing a NULL handle to a C function is a panic. Oxygen does not close or free handles, and does not notice when one is used after closing: that is up to the program. Functions that return a result through a pointer argument, such as `sqlite3_open`, cannot be declared yet.

## Naming a part of a value
    let item = items[0]          // nothing is copied
    let tags = item.tags
    print(item.name, len(tags))
    items.push(other)            // fine: 'item' and 'tags' are not used again

A `let` may name an item or a field that holds a list, map or set. The name is read-only and reads the value where it is. Until the last line that uses the name, the variable it is part of cannot change, and the compiler says so. A `var` cannot name a part, and the name cannot be returned or stored: use `copy()` for a value of your own. A borrow declared outside a loop and used inside it lasts for the whole loop.

## Changing items in a loop
    for var p in players { p.score += 1 }
    for i, var x in xs { x = x * 10 + i }
    for var row in grid { for var v in row { v *= 2 } }

With `var`, `x` is the item itself, in the list or array, so nothing is copied. The list must be in a `var` (or a `var` parameter), and its name, or the name of the struct that holds it, cannot appear anywhere inside the loop: `x` is changing it. So `push` cannot move the items under the loop. To read other items, or to add and remove, loop over positions with `for i in 0..len(xs)`. A str, map or set cannot be looped over with `var`.

## Swapping and slicing
    a, b = b, a                    // swap
    xs[i], xs[j] = xs[j], xs[i]
    let part = xs[1..4]            // a new list with items 1, 2 and 3

With several targets, every value on the right is worked out first, then they are stored from left to right. It works with plain values (numbers, bools, strs, and structs and enums without lists), not with whole lists or maps.

`a[i..]` runs to the end and `a[..j]` starts at the beginning. `let a, b = 1, 2` declares several names at once. Slicing a list or an array gives a new list, so changing one does not change the other. Bounds outside it panic. Items that hold lists or maps cannot be sliced.

## Returning several values
    fn divmod(a: int, b: int) -> (int, int) { return a / b, a % b }

    let q, r = divmod(17, 5)     // two new names (or: var q, r = ...)
    q, r = divmod(q, 2)          // or into existing variables
    let _, rest = divmod(9, 2)   // _ skips a value

The values can be of any type a function can return, lists and maps included:

    fn evens(n: int) -> ([int], int) {
        var out: [int] = []
        for i in 0..n { if i % 2 == 0 { out.push(i) } }
        return out, len(out)
    }

    let xs, count = evens(10)

A local list or map is moved out, not copied, so returning the same one twice is an error. The other values are worked out first, which is why `len(out)` can follow `out`. A parameter cannot be returned: use `copy(x)`. The caller has to take them apart: they cannot be stored or passed on as one value, except by `return divmod(a, b)` in a function with the same return types. There is no extra run-time cost beyond returning a struct.

## Method calls
`x.f(a, b)` is the same as `f(x, a, b)`, for your own functions and for built-ins, so calls can be chained:

    fn area(r: Rect) -> int { return r.w * r.h }

    print(r.area())
    xs.push(4)
    print(line.trim().upper().split(" "))

There is nothing to declare and no cost at run time. The value before the dot is the first argument, so a function that changes it takes `var` there. For a value of an imported type, `r.area()` also works: it calls `area` from the file that the type is from, here the same as `geometry.area(r)`. A function of the same name in your own file wins. The one limit: after a generic function, as in `x.pick().area()`, store the result first.

## Checks
A crash says which value was wrong: `panic: index out of bounds: index -1, length 3 (line 4)`, `panic: missing key "bob" (line 9)`, `panic: not a number: "12a" (line 2)`.

`panic("no such user")` stops the program the same way with your own message, and a function may end with it instead of `return`. `input("name? ")` shows a prompt before it reads a line.

`assert(x > 0)` or `assert(x > 0, f"bad x: {x}")` stops with `panic: assertion failed: bad x: -1 (line 3)` when the condition is false. The message is worked out only when the check fails (messages are cut at 400 bytes). Checks are always on, also in `build`. A program that defines its own `assert` uses its own.

## Compile errors
Each error names the file, line and column, shows that line, and often says what to write instead:

    game.og:2:15: error: unknown variable 'nope'
        print(1 + nope)
                  ^

Columns count characters from 1, and a tab counts as one. A mistake inside `{ }` in an f-string is reported at the start of the f-string. There is no `^` when the column is the first thing on the line.

When functions have type errors, one run reports the first one in each function, up to 10 of them, so they can be fixed together. A syntax error (such as a missing bracket) or a bad declaration stops at the first.

## Formatting code
`oxy fmt file.og ...` rewrites files with each line indented by four spaces per level of brackets (one more after a line that ends in an operator), and removes spaces at line ends and empty lines at the end. It does not change anything inside a line, or inside a `/* */` comment after its first line, and it never changes what the program means. `oxy fmt --check file.og` changes nothing, names the files that are not formatted and exits with status 1, which suits a script or a commit hook.

## Debugging
    python oxy build game.og --debug
    gdb ./game
    (gdb) break game.og:12        # or an imported file, such as board.og:30
    (gdb) run
    (gdb) next                    # one line;  step  goes into a function
    (gdb) print o_score           # a variable called score
    (gdb) bt                      # how the program got here

`--debug` turns optimization off and records which `.og` line each piece of the program came from. Names are those of the generated C: a variable `x` is `o_x`, a function `f` is `fn_f`, and a str shows as its pointer `p` and length `len`. The built-in helpers such as `map` appear as lines of `oxygen.c`. Tried with gdb on Linux only.

### Which calls led to a panic
    $ oxy run shop.og --trace
    panic: index out of bounds: index 5, length 1 (line 1)
      in get (line 1)
      called from total (line 3)
      called from main (line 5)

`--trace` works with `run`, `build` and `test`, and needs no debugger. Each function keeps its name and the line it is on, so a program with very many small calls runs slower (`bench/calls`: 66 ms to 95 ms). Without `--trace` there is no cost. At most 20 calls are printed, also for a stack overflow. Anonymous functions are not listed, and inside a `parallel for` the line of the function holding the loop is not updated.

## Writing tests
    fn add(a: int, b: int) -> int { return a + b }

    fn test_add() { assert(add(2, 2) == 4, "2 + 2") }

`oxy test file.og` runs every function in that file whose name starts with `test_`. Such a function takes nothing and returns nothing. Each runs in its own process, in the order written, so a panic or a failed `assert` fails that test and the others still run. The exit status is 1 if any failed. The file does not need a `main`, and `main` is not run. Tests in imported files are not run.

## Environment variables
`env("HOME")` returns the value of an environment variable, or `""` when it is not set (also when it is set to nothing). Names of 256 bytes or more give `""`. Your own function called `env` is used instead. On Windows, a value with characters outside the system code page may not come through unchanged.

## Text by character
`len` and `s[i]` count bytes. `chars(s)` gives the characters as a `[str]`, so `len(chars("né"))` is 2 and `chars("né")[1]` is `"é"`. It builds a new list each time, so keep it in a variable when indexing in a loop, and use `for c in s` just to walk the text. A character here is one Unicode code point: an accent typed as a separate mark counts on its own.

## Dates
`unix_time()` is the current time as whole seconds since 1970. `format_time(t, pattern)` writes such a time in the local time zone, using `%Y` year, `%m` month, `%d` day, `%H` hour (0 to 23), `%M` minute, `%S` second and `%%` for a percent sign:

    print(format_time(unix_time(), "%Y-%m-%d %H:%M"))

Any other `%` code is a panic. There is no date parsing or date arithmetic yet beyond adding seconds. Set the `TZ` environment variable before starting a program to change its time zone on Linux and macOS.

## Time
`time_ms()` returns milliseconds from a clock that never goes backwards. Only differences mean anything: `let start = time_ms()`, then `time_ms() - start`.

## Math
`sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2(y, x)`, `exp`, `log` (natural), `log2` and `log10` take and return floats; angles are in radians. A value outside a function's range gives `nan` or `inf`, as in C. Your own function with one of these names is used instead.

## Constants
    let WIDTH = 40
    let CELLS = WIDTH * 20
    let TITLE = "Snake"

A `let` outside any function is a constant. It can be an int, float, bool or str, built from literals and the constants above it (`+ - * / %`, `-`, `not`, and `+` to join strings). It is worked out while compiling, so it costs nothing at run time, and mistakes such as overflow or division by zero are compile errors. An int constant can be an array size or repeat count: `[0; CELLS]`. There are no global variables.

## JSON
    import "json"

    let user, err = json.parse(read_file("user.json"))
    if err != "" {
        eprint(err)                                      // such as: expected ':' on line 3
        exit(1)
    }
    print(json.get_str(user, "name", "?"), json.get_int(user, "age", 0))
    for tag in json.items(json.get(user, "tags")) { print(json.encode(tag)) }

`parse` returns the value and `""`, or `JNull` and what is wrong. A value is a `json.Json`: `JNull`, `JBool(bool)`, `JInt(int)`, `JNum(float)`, `JStr(str)`, `JList([json.Json])` or `JObject([json.Field])`, where a field has a `key` and a `value`. A whole number that fits in an int is a `JInt`, so large ids keep every digit; other numbers are `JNum`. Objects keep their order.

`get_str`, `get_int`, `get_num` and `get_bool` take an object, a key and a fallback for a key that is missing or holds another kind. `get_int` does not accept `30.0`; `get_num` accepts both kinds of number. `get(value, key)` and `items(value)` return **copies**, so in a hot loop use `match` instead, which copies nothing. A lookup goes through the object's fields one by one.

To write JSON, build a value and call `encode`, which adds no spaces:

    let doc = json.JObject([json.Field("id", json.JInt(7)), json.Field("tags", json.JList([]))])
    print(json.encode(doc))                              // {"id":7,"tags":[]}

A float that is infinite or not a number is written as `null`. Values nested more than 500 deep are rejected. On one 1-core Linux VM with gcc, parsing a 7.7 MB file took 0.11 s (Python's `json`: 0.07 s) and encoding it 0.06 s (Python: 0.07 s). The module is written in Oxygen and compiled into programs that import it. A `json.og` of your own next to the program is used instead.

## Modules
    // geometry.og
    fn area(w: int, h: int) -> int { return w * h }

    // main.og
    import "geometry"
    fn main() { print(geometry.area(3, 4)) }

`import "name"` loads `name.og` from the same folder, and its functions are called as `name.thing(...)`, so two files cannot clash.

A larger program can use folders. `import "core/shapes"` loads `core/shapes.og`, and it is still used as `shapes.thing(...)`. The path is looked up beside the importing file first, then from the folder of the main file, so a file in `ui/` can import `core/shapes` too. There is no `..`, and two imported files cannot have the same name, even in different folders.

    game/
      main.og              import "core/board"   and   import "ui/screen"
      core/board.og
      ui/screen.og         import "core/board"

`oxy check` or `oxy test` on a file inside a folder treats that file's folder as the top, so an import that starts from the program's folder is not found there. Check from the main file.

 Imports go at the top of a file. A file is loaded once however often it is imported, and files cannot import each other in a circle. Everything compiles into one program, so calls between files cost nothing extra. A compile error or panic in an imported file names that file.

An imported file's constants are used as `name.THING`, also in array sizes and in other constants: `let CELLS = board.WIDTH * 2`. A variable cannot have the name of an imported file that has constants.

Its structs are used as `name.Type`, both as a type and to build one: `var p: geometry.Point = geometry.Point(1, 2)`.

Its enums work the same way: `name.Shape` is the type, and `name.Circle` builds a variant and names it in a `match` arm: `geometry.Circle(r) { }`. Inside the file that declares them, leave the `geometry.` off.

An imported file's functions see the built-ins, that file's own declarations and what it imports, not the main file.

## Packages
A package is a git repository with `<name>.og` at its top. It is used like any other file:

    oxy add https://github.com/someone/vec --ref v1     # a tag, branch or commit; without --ref, the latest
    # then, in your program:   import "vec"    and    vec.add(a, b)

    oxy install           # after cloning a project: fetch what its oxy.json lists
    oxy update [name]     # move to the newest commit that each ref names
    oxy remove vec

`add` writes `oxy.json`, which lists what you asked for and pins every package, including the ones your packages need, to a commit. Commit `oxy.json`, and leave `oxy_modules/`, where the files are put, out of git. `git` must be installed, and private repositories work when your git can read them. A folder that is a git repository can be added too (`oxy add ../vec`), which takes what is committed there. If a command fails, nothing is changed.

To publish one, put `name.og` at the top of a repository (`-` in the repository's name becomes `_`, or set `"name"` in its `oxy.json`) and tag a version. Its own packages are listed in its `oxy.json`.

For now all packages share one set of names: two files called `util.og`, in your project or in any package, are an error when both are imported. A package cannot bring its own `.c` files or declare generic enums, and there is no registry or choosing between version ranges. **A package is code that runs as you, and it can call C: add only ones you trust.**

## Enums and match
    enum Shape { Circle(float), Rect(float, float), Empty }

    fn area(s: Shape) -> float {
        match s {
            Circle(r) { return 3.14159 * r * r }
            Rect(w, h) { return w * h }
            Empty { return 0.0 }
        }
    }

A variant is written by its name alone (`Empty`), or with its enum in front (`Shape.Empty`, `Shape.Circle(1.0)`), both to build it and in a `match` arm. The second form is for enums declared in the same file; for an imported file write `file.Empty`. In a `match` arm the name alone also works for an imported enum, because the matched value says which enum is meant.

`match` must list every variant exactly once, or end with an `else` arm for the ones not listed. Several variants can share an arm, by name only (`Block, Barrier { hit() }`):

    match s {
        Empty { return true }
        else { return false }
    }

Leaving out `else` is safer when you want the compiler to point at every `match` after you add a variant. Variant names are unique across the program. A variant can hold int, float, bool, str, struct, enum and list values. An enum cannot hold itself except through a list. An enum with a list in any variant is move-only, like a struct with a list; `match` borrows it, so the matched variable cannot change inside an arm, and the names bound to lists are read-only. It can be returned and pushed to or popped from a list, moving each time. Other enums are copied like structs.

`match` also takes an int or a str. Each arm lists one or more constant values (literals or constants) separated by commas, and the match must end with `else`:

    match command {
        "quit", "q" { return }
        "help" { show_help() }
        else { print(f"unknown: {command}") }
    }

## Trees and other recursive types
A struct or enum can hold itself through a list, which is enough for trees and syntax trees:

    struct Node { name: str, kids: [Node] }
    enum Expr { Num(int), Add([Expr]) }

    let tree = Node("root", [Node("leaf", [])])
    let sum = Add([Num(2), Num(3)])

These values are never copied, but a variable can move into the value that replaces it, or into a returned one, when it is used there once:

    var left = Num(1)
    left = Add([left, Num(2)])     // wraps the old tree in a new one
    return Node("root", [child])      // child is a local variable

Holding itself directly (`next: Node`) is an error, since the value would have no end. These values are move-only like other values with lists, and `print` and `==` work on them. Freeing, printing and comparing them is recursive, so a chain hundreds of thousands of levels deep can stop with `panic: stack overflow`.

## Formatting text
`f"..."` puts values into a str: `f"{name} is {age + 1}"` is the same as `name + " is " + str(age + 1)`. The braces take any value that `print` can show, lists, maps, sets, structs and enums included, and `str(x)` gives the same text. Write `{{` and `}}` for plain braces. A float can be given a number of decimal places, 0 to 17: `f"{price:.2}"` (`.2f` works too). A width pads with spaces to that many characters, for columns: `{x:8}` puts numbers on the right and text on the left, `{x:>8}` and `{x:<8}` choose the side, `{n:05}` pads a number with zeros, and `{x:8.2}` combines a width with decimal places. A str may be quoted inside the braces, as in `f"{words.join(", ")}"`. There are no other format options.

## Comparing
`==` and `!=` compare whole values: lists, arrays, structs, enums, maps and sets are equal when everything in them is equal (`color == Red`, `xs == []`, `counts == {}`). The order in which keys were added does not matter.

## Printing
A float is written with 15 significant digits, or 16 or 17 when that is needed to read back the same value, so `float(str(x)) == x` and `0.1 + 0.2` prints as `0.30000000000000004`. Use `{x:.2}` for a fixed number of decimals.

`print`, `write` and `eprint` take any value. A str on its own is written as it is; inside a list, struct, enum or map it is quoted:

    print([1, 2], Point(1.5, 2.0), Circle(3.0))   // [1, 2] Point(1.5, 2) Circle(3)
    print(names, ages)                            // ["ann", "bo"] {"ann": 31, "bo": 7}

## Input
    var total = 0
    while not eof() { total += int(input()) }
    print(total)

`abs(x)`, `min(a, b)` and `max(a, b)` work on int or float; both values of `min` and `max` must have the same type. `abs` of the smallest int panics with `integer overflow`. With floats, `min` and `max` ignore a NaN if the other value is a number. If your program defines its own function with one of these names, that one is used instead.

`<`, `<=`, `>` and `>=` also compare strings, in the same byte order as `sort`.

Building a str piece by piece with `s += x` (or `s = s + x`) is fast: it grows `s` in place.

`sort(xs)` sorts a `var` list or array of int, float or str in place, smallest first. Strings are ordered by their bytes, so capitals come before lowercase, and NaN floats go last. Each type has its own compiled sort, and long lists of int use a radix sort, which needs a temporary buffer of the same size (without the memory for it, they are sorted in place). If your program defines its own `sort`, that one is used instead.

`sorted(xs)` and `reversed(xs)` return a new list, sorted or back to front, and leave `xs` as it was.

`sort_by(xs, key)` sorts a `var` list or array of anything by a key: `key` is the name of your own function that takes one item and returns an int, float or str. Items with equal keys keep their order, and `key` is called once for each item.

    fn age(p: Person) -> int { return p.age }

    sort_by(people, age)        // or people.sort_by(age)

`sum(xs)` adds up a list or array of int or float (0 when empty; an int sum panics on overflow). `min(xs)` and `max(xs)` with one value give the smallest or largest item of a list of int, float or str, and panic when there are none. With two values, `min(a, b)` and `max(a, b)` take strs too. Your own function with one of these names is used instead.

`contains(s, part)` tells whether a str has `part` in it, and `contains(xs, x)` whether a list or array has the value `x`, compared as `==` does.

`find(s, part)` gives the byte position of the first `part` in `s`, or -1 if it is not there. `find(xs, x)` gives the position of the first `x` in a list or array, or -1. `join(words, ", ")` puts a list or array of str into one str with the separator between them; `", ".join(words)` does the same. If your program defines its own `find` or `join`, that one is used instead.

`replace(s, from, to)` returns a new str with every `from` changed to `to`, left to right; `from` cannot be empty. `reverse(xs)` turns a `var` list or array around in place. If your program defines its own `replace` or `reverse`, that one is used instead.

`trim(s)` removes spaces, tabs and line ends from both sides without copying. `floor`, `ceil` and `round` take a float and return a float (`round` takes halves away from zero); use `int()` on the result for an int. `pow(a, b)` takes two ints or two floats. An int `pow` panics on overflow or a negative exponent. Your own function with one of these names is used instead.

`chr(n)` is the opposite of `s[i]`: a one-byte str from a number 0 to 255, so `chr(s[0] + 1)` turns "a" into "b". Any other number panics.

`starts_with(s, part)` and `ends_with(s, part)` test either end of a str. `lower(s)` and `upper(s)` return a new str with the letters A to Z changed; other characters, including accented ones, stay as they are.

`lines(text)` returns the lines of a str as a `[str]`, without the `\n` or `\r\n` endings; a final line ending does not add an empty line. `count(text, part)` (or `text.count(part)`) counts how often `part` appears without overlapping, and panics if `part` is empty. `count(xs, x)` counts the items of a list or array equal to `x`; with a function, as in `xs.count(is_even)`, it counts the items that pass. Counting a value or text is allowed in a `parallel for`. Ints divide with `/`: `//` starts a comment, and `n // 2` with only a number after it is an error, so the mistake cannot go unnoticed.

    for line in read_file("data.txt").lines() { print(line.count(",")) }

`split(line, " ")` returns the parts of a string as a `[str]`. Empty parts are kept, so two spaces in a row give a "" between them. The separator can be longer than one byte but not empty.

    for word in split(input(), " ") {
        if is_int(word) { total += int(word) }
    }

`args()` returns the command-line arguments as a `[str]`, without the program name: `oxy run sum.og data.txt`, or `sum data.txt` once built. Put `--` before an argument that looks like an `oxy` option.

`input()` reads one line without its line ending, and returns "" once there is nothing left, so use `eof()` to tell that apart from an empty line. `read_file(path)` returns a whole file as a str. `int(s)` accepts an optional `-` and digits only; `is_int(s)` tells you whether `int(s)` would succeed, so check it first for text you do not control. `float(s)` and `is_float(s)` work the same way for decimals such as `-12`, `3.5` or `2.5e-3`; spaces, `+5`, `.5`, `5.`, `inf`, `nan` and values too large for a float are rejected. A file that cannot be opened, or text that is not a number, stops the program with a panic. `write_file(path, text)` creates the file, or replaces what was in it, and panics if it cannot be written. It cannot be used in a parallel loop.

`exit(code)` ends the program with a status from 0 to 255; a path that ends in it needs no `return`. `eprint` works like `print` but writes to standard error. Neither can be used in a parallel loop.

`input()` and `key()` both read the keyboard, so do not mix them.

## Reading files without stopping
    match try_read_file("notes.txt") {
        FileText(text) { print(len(text)) }
        FileError(why) { eprint(why) }
    }

`try_read_file(path)` returns a `FileRead`, which is `FileText(str)` with the whole file or `FileError(str)` with the reason: `no such file`, `permission denied`, `cannot open file` or `cannot read file`. `read_file` still panics on failure. The names `FileRead`, `FileText` and `FileError` are only taken in a program that calls `try_read_file`.

    match try_write_file("notes.txt", "hello") {
        Written { }
        WriteError(why) { eprint(why) }
    }

`try_write_file(path, text)` returns a `FileWrite`, which is `Written` or `WriteError(str)` with the reason: `no such file` (a folder in the path is missing), `permission denied`, `cannot open file` or `cannot write file`. A failed write can leave a partial file. `write_file` still panics on failure. The names `FileWrite`, `Written` and `WriteError` are only taken in a program that calls `try_write_file`. It cannot be used in a parallel loop.

## Files and folders
    for name in list_dir("notes") {
        let path = "notes/" + name
        if is_file(path) { print(name, len(read_file(path))) }
    }

`list_dir(path)` returns the names in a folder as a `[str]`, sorted by their bytes, without `.` and `..` but with hidden files. The names do not include the folder. It panics with `cannot open folder` if the path is missing, is not a folder or may not be read, so check with `is_dir(path)` first when unsure. `is_file(path)` and `is_dir(path)` return false when there is nothing there (or it cannot be looked at). Your own function with one of these names is used instead. On Windows, names with characters outside the system code page may not come through unchanged.

`append_file(path, text)` adds to the end of a file, creating it if needed, and panics if it cannot. `make_dir(path)`, `remove_file(path)` and `rename_file(from, to)` return a bool instead of panicking:

    if not make_dir("logs") { eprint("cannot make logs") }
    append_file("logs/run.txt", "started\n")
    rename_file("logs/run.txt", "logs/old.txt")

`make_dir` is true when the folder is there afterwards, also if it already was; the folder above it must exist. `remove_file` does not remove folders. `rename_file` also moves, and replaces a file already at `to`; moving to another drive gives false. None of the four can be used in a parallel loop, and your own function with one of these names is used instead.

## Paths and large files
`base_name("a/b.txt")` is `"b.txt"`, `dir_name` of it is `"a"` and `extension` is `".txt"`. `join_path("a", "b")` is `"a/b"`, and a second part that starts with `/` is returned as it is. A path that ends in `/` has an empty base name. `\` also separates parts in the first three. Your own function with one of these names is used instead.

`read_part(path, start, count)` returns up to `count` bytes of a file, starting at byte `start`, and `""` past the end, so a file too big for memory can be handled in pieces:

    var at = 0
    while true {
        let part = read_part("big.log", at, 65536)
        if part == "" { break }
        at += len(part)
    }

A piece can end in the middle of a line. Each call opens the file again, so use large pieces. It panics when the file cannot be opened. Tried on Linux only.

## Running other programs
    let code, out = run(["git", "rev-parse", "--short", "HEAD"])
    if code != 0 { eprint("not a git folder"); exit(1) }
    print(out.trim())

`run` takes the program's name and its arguments as a list of str, starts it, waits, and returns its exit status and everything it wrote to standard output. Input and error output are shared with your program. No shell is involved, so spaces, `*` or `;` in an argument mean nothing special; use `run(["sh", "-c", "ls | wc -l"])` when you want a shell, and never put text you do not control into that line. A program that cannot be started gives status 127 (on Linux and macOS a program can also return 127 itself), and one ended by a signal gives 128 plus its number. `run` cannot be used in a parallel loop, and your own function called `run` is used instead. To fetch a web page, call `curl`:

    let code, page = run(["curl", "-fsSL", url])

On Windows the folder of your program and the current folder are searched before `PATH`, batch files (`.bat`, `.cmd`) are not started, arguments with characters outside the system code page may not come through, and this part has been compiled but not yet run there.

## Sets
    var seen: {str} = {}
    for word in split(input(), " ") {
        if word not in seen { print(word) }
        seen.add(word)
    }
    var primes = {2, 3, 5}          // the first value gives the type

A set holds each int or str once. `add(s, x)` puts one in (nothing happens if it is there), `del(s, x)` takes it out, `has(s, x)` or `x in s` tests for it, `len(s)` counts, `keys(s)` gives a list, and `for x in s` goes through them in the order they were added. A set behaves like a map without values: it is copied with `copy(s)`, changed only through a `var`, moved when returned, and compared with `==`. It cannot be indexed, and a map cannot hold sets yet. Writing the same constant twice in `{ }` is a compile error. Your own function called `add` is used instead.

## Maps
    var count: {str: int} = {}
    for w in split(input(), " ") { set(count, w, get(count, w, 0) + 1) }
    print(len(count), has(count, "fig"))

Keys are int or str. Int keys that are close together, such as ids and counters, are stored close together, which keeps large maps fast. While the keys are consecutive and added in order (`100, 101, 102 ...`) and none is removed, a key is found by its position without hashing. A gap or a `del` falls back to hashing. `keys(m)` and `values(m)` give new lists in the order the keys were added (`values` not for values that hold lists). `m[k] += x` and `set(m, k, get(m, k, 0) + 1)`, where `k` and the added value are names or literals, look the key up once.

A small table can be written where a map is declared or returned:

    var ages = {"ann": 31, "bo": 7}          // the first pair gives the type
    var groups: {str: [int]} = {"odd": [1, 3], "even": []}

Pairs are added in the written order, and writing the same constant key twice is a compile error.

    m["fig"] = 1              // adds or replaces
    m["fig"] += 1             // panics with `missing key` if it is not there
    print(m["fig"])           // so does reading
    print(get(m, "kiwi", 0))  // a fallback instead of a panic

`set(m, key, value)` is the same as `m[key] = value`, `get(m, key, fallback)` returns the fallback when the key is missing, `has` and `len` do what they say. `del(m, key)` removes a key and does nothing if it is missing. `for k in m` gives the keys in the order they were added (a removed key that is set again goes to the end); keys cannot be added or removed inside that loop. A map is freed with its variable, cannot be copied, and is changed only through a `var`. It can be passed to functions, and a function can return one (a local map, `{}` or another function's result, but not a parameter); it is moved to the caller, not copied. A struct can have map fields (`bank.owners["bo"] += 1`, `for k in bank.owners`); such a struct is moved and never copied. `Bank({})` starts an empty one. Lists can hold maps (`var rows: [{str: int}] = []`, `rows[0]["a"] += 1`). For now a map cannot be stored in an array, and a map cannot hold maps or the struct it belongs to. A program that defines its own `set`, `get`, `has` or `del` uses its own.

A value can be a list, or hold one. Such a value is never copied, so `get` does not work on it: `m[key]` uses it where it is. `m[key] = value` moves a new value in.

    var groups: {int: [str]} = {}
    for w in words {
        if not has(groups, len(w)) { set(groups, len(w), []) }
        push(groups[len(w)], w)
    }

Inside `for k in m` the values can be changed in place, as in `sort(m[k])`, and `m[k] = v` replaces one, but `set`, `del` and assigning `m` are errors there.

## Lists and changeable parameters
A `let` or `var` without a type, such as `var xs = [Bag([])]`, is a list when its items hold lists, since a fixed array cannot.

    var xs: [int] = [1, 2]
    push(xs, 3)
    let last = pop(xs)
    insert(xs, 0, 5)                        // before position 0; len(xs) adds at the end
    let gone = remove(xs, 1)                // takes the item out and returns it
    var other: [int] = copy(xs)             // a separate list with the same items
    var grid: [int] = [0; width * height]   // n copies; n is worked out at run time

    fn add_one(var n: int) { n += 1 }   // the caller's variable changes

`a + b` is a new list with the items of both (`xs + [x]`). `xs += ys`, or `extend(xs, ys)`, adds a copy of every item of `ys`, a list or array of the same type, to the end of `xs`.

A list is freed when its variable goes out of scope. A function can return a list; it is moved to the caller, not copied:

    fn squares(n: int) -> [int] {
        var out: [int] = []
        for i in 0..n { push(out, i * i) }
        return out
    }

A local variable that is never named again also moves into a `push`, struct or variant, so `grid.push(row)` or `JList(items)` needs no `copy()`. This applies to a variable declared in the same block, in a statement that is not a loop or `if`, and with no anonymous function at or after it.

You can return a local list, a literal or another function's result, but not a parameter. A literal can be passed straight to a function: `total([1, 2, 3])`. `copy(x)` makes a separate copy, all the way down, of a list, a map, or a struct or enum that holds one. Lists cannot yet be stored in arrays.

Lists can hold lists:

    var grid: [[int]] = [[0; width]; height]   // each row is its own list
    grid[y][x] = 1
    push(grid, [])
    for row in grid { print(len(row)) }

A row is never copied: `let row = grid[0]` is an error. Read it in place, pass it to a function, loop over it, or `pop` it out.

A struct can have list fields. Such a struct is never copied: `let c = b` is an error, but you can pass it to functions, change it through a `var` parameter, or assign it a newly built one. A function can return one the same way it returns a list. It can be put in a list, but not in an array. `push` moves a new value in (`push(bags, Bag([], 0))`, or a function result), `pop` moves it out, and you can change an element in place (`push(bags[0].items, 1)`). `let b = bags[0]` is an error because it would copy.
A variable passed to a `var` parameter cannot also appear in another argument of the same call.

## Window UI (Windows only)
`window(title, width, height)`, `running()`, `rect(x, y, w, h, color)`, `triangle(x1, y1, x2, y2, x3, y3, color)`, `text(x, y, value, color)`, `show()`.
`key()` reads keys (1-4 are arrows, 5 is a left click, 8 Backspace, 13 Enter, 27 Esc; letters come in lower case) and `sleep(ms)` keeps the window responsive. After a click, `mouse_x()` and `mouse_y()` say where it was. `key_text()` is the character that the last `key()` read, as typed, so capitals and any language work. `text()` draws UTF-8.

## Parallel loops
`parallel for i in 0..n sum total { total += work(i) }` uses all cores. The loop, and any function it calls, cannot print, read input or use `random()`, `sleep()` or the window.

## Tests
    python tests/run.py     # cases, `oxy test`, plus snake games on Linux/macOS
    python tests/lang.py    # lists and var parameters (needs gcc with sanitizers)
    python tests/fuzz.py    # damaged sources must give errors, not crashes
    python tests/random_programs.py   # random programs, output compared with Python, under sanitizers (needs gcc)
    python tests/docs.py    # the tutorial's examples and the reference (also part of run.py)

## Roadmap to 1.0
What is left before Oxygen is a stable language that other coders can rely on.

<!-- progress -->
**Overall: 68% (52/76)**

| Area | Done |
|---|---|
| Core language | 81% (18/22) |
| Safety and correctness | 62% (5/8) |
| Standard library | 73% (11/15) |
| Tools | 80% (12/15) |
| Speed | 33% (2/6) |
| Platforms and release | 40% (4/10) |
<!-- /progress -->

The percentage counts ticked tasks. It is not a measure of effort, and the open tasks are mostly much bigger than the finished ones, so it looks closer to done than it is.

**Rule for ticking.** Change `[ ]` to `[x]` only when the work is merged into `main`, has a test or a recorded measurement, is described in this README, and `tests/run.py`, `tests/lang.py` and `tests/fuzz.py` pass. Do it in the same pull request as the work, then run `python tests/readme.py --fix`. If a finished task breaks, untick it. New work that 1.0 needs gets a new line.

### Core language · 81% (18/22)
- [x] Basic types, `let` and `var`, `if`, `while`, `for`, functions
- [x] Structs, fixed arrays, lists and maps
- [x] Enums with values, and `match` that must cover every case
- [x] Strings, slices and f-strings
- [x] Several return values
- [x] Imports across files
- [x] Passing named functions as parameters
- [x] Generic functions
- [x] Generic structs
- [x] Generic enums, such as `Option[T]` and `Result[T]`
- [x] Generic enums declared in imported files
- [ ] Enums or maps inside variants
- [x] Source files in folders
- [x] Built-in `Option` and `Result`
- [x] A standard way to return and pass on errors (`try`), instead of only a panic
- [x] Anonymous functions that use nothing around them
- [x] Closures that copy numbers, bools, strs and plain structs
- [x] Closures that read lists and maps around them
- [ ] Storing functions in variables, structs and lists (variables and struct fields done; plan for the rest in [#165](../../issues/165))
- [ ] A way for different types to share behaviour (traits or interfaces)
- [ ] Public and private names in modules
- [x] Text by character: length and indexing, with `chars(s)`

### Safety and correctness · 62% (5/8)
- [x] Index, overflow, divide-by-zero and shift checks
- [x] Lists and maps freed without a garbage collector, with copy and move rules
- [x] Sanitizer tests for lists and `var` parameters
- [x] Fuzzer: damaged source gives an error, not a compiler crash
- [x] Fuzzer that runs valid random programs under sanitizers
- [ ] Type check generic code that is never used
- [ ] A written language specification
- [ ] A review of the ownership rules against that specification

### Standard library · 73% (11/15)
- [x] Math, sorting and common string functions
- [x] Reading and writing whole files, command-line arguments, input
- [x] Calls into C with numbers, bools and strings
- [x] C handles, such as `FILE *`
- [x] Your own `.c` files compiled into the program
- [ ] Calls into C with byte buffers and out parameters, without a C helper ([#117](../../issues/117))
- [x] Folders, paths and reading large files in pieces
- [ ] Binary data
- [x] Sets
- [x] Dates and clock time
- [x] Reading environment variables
- [x] Running other programs
- [x] JSON
- [ ] Networking
- [ ] General threads, beyond `parallel for`

### Tools · 80% (12/15)
- [x] `run`, `build` and `check` commands
- [x] Errors with the file, line and a hint
- [x] VS Code syntax highlighting
- [x] Compile errors shown in VS Code on save
- [x] Errors with the column
- [x] Several errors in one run
- [x] Code formatter: indentation (`oxy fmt`)
- [ ] Code formatter: spacing inside lines
- [x] `oxy test` for users' own tests
- [x] Debugging that steps through `.og` lines
- [x] Language server: completion and errors while typing
- [x] Language server: hover and go to definition
- [ ] Language server: rename, and completion from checked types
- [x] Package manager: git repositories, pinned to commits
- [ ] A package index, version ranges, and packages that do not share one set of file names

### Speed · 33% (2/6)
- [x] Native executables through a C compiler
- [x] Benchmarks against C, C++, Rust and Python
- [ ] Every benchmark within 10% of C ([#76](../../issues/76))
- [ ] Maps as fast as C++ ([#96](../../issues/96))
- [ ] `parallel for` on several cores with zig ([#39](../../issues/39))
- [ ] Fast compiling of large programs, measured (reuse of unchanged files)

### Platforms and release · 40% (4/10)
- [x] Builds and passes tests on Linux
- [ ] Tests pass on Windows
- [ ] Tests pass on macOS
- [x] Automatic tests running on every change ([#60](../../issues/60))
- [ ] Window UI beyond Windows
- [x] A license, so others are allowed to use it
- [ ] Install without cloning the repository or setting up Python
- [x] Tutorial and library reference
- [ ] Version numbers, a change log and a promise about breaking changes
- [ ] Programs written by people outside the project, and their problems fixed

## License
Oxygen is under the [Apache License 2.0 with LLVM Exceptions](LICENSE) (`Apache-2.0 WITH LLVM-exception`), Copyright 2026-2027 aymeng and contributors. You may use, change and share it, also commercially, and it includes a patent grant. The exception covers the parts of Oxygen that are copied into the programs it builds: you do not have to add its license or notices to your own programs.
