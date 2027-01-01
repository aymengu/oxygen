# Library reference

Every built-in function. `x.f(a)` is the same as `f(x, a)`. "List" also means a fixed array where nothing changes the length. Your own function with the same name is used instead, except for `push`, `pop`, `print`, `len`, `str`, `int` and `float`. Details are in the [README](../README.md).

## Output and input
| Call | Does |
|---|---|
| `print(a, b)` | Writes the values with spaces, then a new line |
| `write(a, b)` | Writes the values with nothing added: no spaces, no new line |
| `eprint(a)` | Prints to standard error |
| `input()`, `input("name: ")` | One line, without its ending, after showing the prompt; `""` at the end of input |
| `eof()` | True when no input is left |
| `args()` | Command-line arguments as `[str]` |
| `env(name)` | An environment variable, or `""` |
| `exit(code)` | Ends the program, status 0 to 255 |
| `assert(cond, message)` | Panics when `cond` is false; the message is optional |
| `panic(message)` | Stops with `panic: message (line N)`; a function may end with it instead of `return` |

## Numbers
| Call | Does |
|---|---|
| `int(s)`, `int(x)` | Makes an int from a str or float; panics on bad text |
| `float(s)`, `float(n)` | Makes a float |
| `is_int(s)`, `is_float(s)` | Whether the conversion would work |
| `abs(x)`, `min(a, b)`, `max(a, b)` | int or float (`min` and `max` also str) |
| `clamp(x, low, high)` | `x` kept between the two; all three of one type |
| `pow(a, b)` | Two ints or two floats |
| `floor(x)`, `ceil(x)`, `round(x)` | float to float |
| `sqrt(x)`, `exp(x)`, `log(x)`, `log2(x)`, `log10(x)` | float |
| `sin(x)`, `cos(x)`, `tan(x)`, `asin(x)`, `acos(x)`, `atan(x)`, `atan2(y, x)` | Angles in radians |
| `random(n)` | An int from 0 to n - 1; `OXY_SEED` makes it repeatable |

## Text
| Call | Does |
|---|---|
| `len(s)` | Length in bytes |
| `str(x)` | Any printable value as text, written as `print` shows it |
| `chr(n)` | The one-byte str with number `n` |
| `chars(s)` | The characters as `[str]` |
| `lines(s)` | The lines as `[str]` |
| `split(s, sep)` | The parts between each `sep` |
| `join(parts, sep)`, `sep.join(parts)` | One str from a list of str |
| `find(s, part)` | Byte position, or -1 |
| `contains(s, part)` | The same as `part in s` |
| `count(s, part)` | How often `part` appears |
| `starts_with(s, part)`, `ends_with(s, part)` | Tests either end |
| `trim(s)` | Without spaces and line ends at both sides |
| `lower(s)`, `upper(s)` | Changes A to Z only |
| `replace(s, from, to)` | Changes every `from` |
| `repeat(s, n)` | `n` copies joined |

## Lists
| Call | Does |
|---|---|
| `len(xs)` | Number of items |
| `push(xs, x)`, `pop(xs)` | Adds or takes the last item |
| `insert(xs, i, x)`, `remove(xs, i)` | Adds or takes an item at a position |
| `extend(xs, ys)` | Adds a copy of every item of `ys` |
| `copy(x)` | A separate copy of a list, map, set or a value holding them |
| `sort(xs)`, `reverse(xs)` | Changes `xs` |
| `sorted(xs)`, `reversed(xs)` | Returns a new list |
| `sort_by(xs, key)` | Sorts by what the function `key` returns |
| `min_by(xs, key)`, `max_by(xs, key)` | The item whose key is smallest or largest |
| `find(xs, x)`, `contains(xs, x)` | Position or -1; true or false |
| `count(xs, x)`, `count(xs, test)` | Items equal to `x`, or passing `test` |
| `sum(xs)`, `min(xs)`, `max(xs)` | Of all items |
| `map(xs, f)`, `filter(xs, test)` | A new list |
| `for var x in xs { }` | Changes the items; `xs` cannot be named inside |
| `any(xs, test)`, `all(xs, test)` | True or false |

## Maps and sets
| Call | Does |
|---|---|
| `get(m, key, fallback)`, `set(m, key, value)` | Read with a fallback; write |
| `has(m, key)`, `del(m, key)` | Test and remove, for maps and sets |
| `keys(m)`, `values(m)` | New lists in the order added; changing them leaves the map as it was |
| `add(s, x)` | Puts `x` in a set |
| `len(m)` | Number of entries |

## Option and Result
| Call | Does |
|---|---|
| `unwrap_or(x, fallback)` | The value in `Some` or `Ok`, else the fallback |

## Files and programs
| Call | Does |
|---|---|
| `read_file(path)`, `write_file(path, text)` | Whole file; panic on failure |
| `try_read_file(path)`, `try_write_file(path, text)` | The same, returning the reason |
| `append_file(path, text)` | Adds to the end |
| `read_part(path, start, count)` | Up to `count` bytes from byte `start`; `""` past the end |
| `base_name(path)`, `dir_name(path)`, `extension(path)` | `"a/b.txt"` gives `"b.txt"`, `"a"` and `".txt"` |
| `join_path(folder, name)` | Joins with one `/` |
| `is_file(path)`, `is_dir(path)`, `list_dir(path)` | Look at folders |
| `make_dir(path)`, `remove_file(path)`, `rename_file(from, to)` | Return true on success |
| `run([program, argument])` | Returns the exit status and the output |

## Time
| Call | Does |
|---|---|
| `time_ms()` | Milliseconds, for measuring |
| `unix_time()` | Seconds since 1970 |
| `format_time(t, "%Y-%m-%d %H:%M:%S")` | A time as local text |
| `sleep(ms)` | Waits |

## Terminal and window
| Call | Does |
|---|---|
| `key()` | A key press, or 0; arrows are 1 to 4 |
| `clear()`, `home()` | Clears the terminal; moves to the top |
| `x.clear()` | Empties a list, map or set |
| `window(title, w, h)`, `running()`, `show()` | Open, test and update a window (Windows only) |
| `rect(x, y, w, h, color)`, `triangle(x1, y1, x2, y2, x3, y3, color)`, `text(x, y, value, color)` | Draw in it |
| `mouse_x()`, `mouse_y()`, `key_text()` | The last click and the typed character |

## C handles
| Call | Does |
|---|---|
| `is_null(handle)` | Whether a value from C is NULL |
