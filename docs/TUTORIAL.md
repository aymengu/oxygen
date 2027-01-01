# Oxygen tutorial

For people who already program a little. Every example here is run by the tests, and its output is checked.

You need Python 3.8 or newer and clang, gcc or zig. Save an example as `hello.og` and run `python oxy run hello.og` (or `oxy run hello.og` if you installed it, see the [README](../README.md)).

## 1. Hello

```og
fn main() {
    let name = "world"
    print(f"hello, {name}")
}
```
```out
hello, world
```

A program starts at `main`. Put values into text with `f"...{value}..."`.

## 2. Variables and loops

`let` cannot change, `var` can. Types are worked out for you.

```og
fn main() {
    var total = 0
    for i in 1..5 {          // 1, 2, 3, 4: the end is not included
        total += i
    }
    var n = total
    while n > 1 { n /= 2 }
    print(total, n, 7 / 2, 7.0 / 2.0)
}
```
```out
10 1 3 3.5
```

Two ints divide to an int. `//` starts a comment.

## 3. Functions

Parameters and results have types. A `var` parameter changes the caller's variable.

```og
fn square(x: int) -> int { return x * x }

fn bump(var n: int) { n += 1 }

fn divmod(a: int, b: int) -> (int, int) { return a / b, a % b }

fn main() {
    var n = square(4)
    bump(n)
    let q, r = divmod(n, 5)
    print(n, q, r, n.square())    // x.f() is the same as f(x)
}
```
```out
17 3 2 289
```

### How values are passed

A parameter without `var` is read-only, and the caller's value cannot be changed through it. A `var` parameter is the caller's own variable: changes are seen by the caller.

Passing is cheap. Lists, maps, structs that hold them and large structs are passed as a pointer, never copied. Numbers and small structs are copied. You write neither `&` nor `*`.

While a function may change a variable, no other argument of that call can use it. So `f(game, game)` does not compile if `f` takes the first as `var`.

```og
struct Bag { items: [int] }

fn total(b: Bag) -> int { return sum(b.items) }      // nothing is copied
fn add(var b: Bag, x: int) { b.items.push(x) }      // changes the caller's bag

fn main() {
    var bag = Bag([1, 2])
    add(bag, 3)
    print(total(bag))
}
```
```out
6
```

## 4. Lists

```og
fn is_big(x: int) -> bool { return x > 2 }

fn main() {
    var xs = [3, 1, 4]
    xs.push(1)
    print(xs, len(xs), sum(xs), max(xs))
    print(sorted(xs), xs.filter(is_big), xs.count(1), 4 in xs)
    let squares = xs.map(fn(x) { return x * x })   // types come from xs
    for i, s in squares { write(f"{i}:{s} ") }
    print()
}
```
```out
[3, 1, 4, 1] 4 9 4
[1, 1, 3, 4] [3, 4] 2 true
0:9 1:1 2:16 3:1 
```

To change the items where they are, write `for var x in xs { x *= 2 }`. Inside that loop only `x` names the list.

Lists are not copied by `=`. Write `let b = copy(a)` when you want a second one. `let row = grid[0]` names a list inside another without copying it; `grid` cannot change while `row` is still used.

## 5. Text and maps

```og
fn main() {
    let text = "the cat\nthe dog"
    var seen: {str: int} = {}
    for line in text.lines() {
        for word in line.split(" ") {
            seen[word] = seen.get(word, 0) + 1
        }
    }
    for word, times in seen { print(f"{word:<4}{times}") }
    print(upper("abc"), "a,b".replace(",", ";"), "hello"[1..4], text.count("the"))
}
```
```out
the 2
cat 1
dog 1
ABC a;b ell 2
```

## 6. Your own types

A struct is built with its values in order. An enum is one of several shapes, and `match` must cover them all. You may write `Circle` or `Shape.Circle`.

```og
struct Point { x: int, y: int }

enum Shape { Circle(float), Rect(float, float) }

fn area(s: Shape) -> float {
    match s {
        Circle(r) { return 3.14159 * r * r }
        Rect(w, h) { return w * h }
    }
}

fn main() {
    var p = Point(1, 2)
    p.x += 10
    print(p)
    for s in [Circle(1), Rect(2, 3)] { print(f"{area(s):.2}") }
}
```
```out
Point(11, 2)
3.14
6.00
```

A field can have a default. Fields can be named, in the order they are declared, and those with a default may be left out:

```og
struct Player { name: str, lives: int = 3, score: int = 0 }

fn main() {
    print(Player("ada"))
    print(Player(name: "bo", score: 10))
}
```
```out
Player("ada", 3, 0)
Player("bo", 3, 10)
```

`match` can also give a value. Each arm then holds one expression:

```og
enum Light { Red, Yellow, Green }

fn action(l: Light) -> str {
    return match l {
        Red { "stop" }
        Yellow { "wait" }
        Green { "go" }
    }
}

fn main() {
    for l in [Red, Green] { print(action(l)) }
}
```
```out
stop
go
```

## 7. Errors as values

There are no exceptions. `Option` is a value or nothing. `Result` is a value or an error. `try` hands a failure back to the caller.

```og
fn number(s: str) -> Result[int, str] {
    if not is_int(s) { return Err(f"not a number: {s}") }
    return Ok(int(s))
}

fn add(a: str, b: str) -> Result[int, str] {
    return Ok(try number(a) + try number(b))
}

fn main() {
    for input in ["2", "x"] {
        match add("1", input) {
            Ok(n) { print(n) }
            Err(why) { print(why) }
        }
    }
    print(number("?").unwrap_or(0))
}
```
```out
3
not a number: x
0
```

A mistake in the program itself, such as an index past the end, stops it with a `panic:` message that names the line.

## 8. A small tool

This counts the lines of a file you name: `oxy run count.og notes.txt`.

```og
fn main() {
    let names = args()
    if len(names) == 0 {
        print("usage: count FILE")
        return
    }
    match try_read_file(names[0]) {
        FileText(text) { print(len(text.lines()), "lines") }
        FileError(why) {
            eprint(names[0] + ":", why)
            exit(1)
        }
    }
}
```
```out
usage: count FILE
```

## 9. Tests and building

Functions named `test_...` run with `oxy test file.og`:

```og
fn double(x: int) -> int { return x * 2 }

fn test_double() { assert(double(2) == 4, "double") }

fn main() { print(double(21)) }
```
```out
42
```

`oxy build file.og` writes a native program that needs neither Python nor a C compiler to run.

Next: the [library reference](REFERENCE.md), and the [README](../README.md) for modules, generics, JSON, calling C and parallel loops.
