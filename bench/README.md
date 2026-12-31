# Benchmarks

Oxygen, Rust, C++, C and Python: run time, compile time and out-of-bounds behavior.
Needs gcc, g++, rustc and Python 3 (Linux or macOS).

    python3 bench/run.py

Times are medians of 5 runs, in seconds. The `.js` files are kept for running with Node by hand.

## Maps

    python3 bench/maps.py

Ten million increments of an int key (`seq`, `scattered`: 100,000 keys; `big`, `big_scattered`: 2,000,000) and two million of a str key (`str`, 50,000). Best of 11 runs in seconds, gcc 13.3 -O3, one shared cloud VM core, 2026-12-31. Timings on this machine vary, so read small differences as noise.

| Case | Oxygen before | Oxygen now | C++ unordered_map |
|---|---|---|---|
| seq | 0.180 | 0.124 | 0.183 |
| scattered | 0.199 | 0.224 | 0.278 |
| big | 1.077 | 0.431 | 0.330 |
| big_scattered | 1.623 | 1.129 | 1.770 to 2.076 |
| str (unchanged code) | 0.239 | 0.274 | 0.316 to 0.529 |

"Now" keeps 8 int keys in a row in neighbouring slots. In a separate stress test this made looking up absent keys next to keys spaced 8 apart 30 to 40% slower, and some random-key runs about 10% slower.
