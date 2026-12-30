# Baseline

Commit 21a1bc5. Median of 5 runs, seconds.

Intel Xeon (cloud VM, 1 core), Linux, GCC 13.3.0, rustc 1.75.0, Python 3.12.3.

```
primes  Oxygen  run   0.508  compile  0.088
primes  Rust    run   0.509  compile  0.169
primes  C++     run   0.835  compile  0.201
primes  C       run   0.833  compile  0.029
primes  Python  run  12.703  compile  0.023
primes outputs: {'216816'}
loop    Oxygen  run   0.190  compile  0.081
loop    Rust    run   0.172  compile  0.144
loop    C++     run   0.159  compile  0.206
loop    C       run   0.158  compile  0.026
loop    Python  run   2.894  compile  0.022
loop outputs: {'32925'}
calls   Oxygen  run   0.031  compile  0.111
calls   Rust    run   0.043  compile  0.149
calls   C++     run   0.024  compile  0.227
calls   C       run   0.023  compile  0.058
calls   Python  run   1.391  compile  0.020
calls outputs: {'54082300'}
arrays  Oxygen  run   0.041  compile  0.084
arrays  Rust    run   0.042  compile  0.154
arrays  C++     run   0.040  compile  0.201
arrays  C       run   0.040  compile  0.029
arrays  Python  run   1.157  compile  0.021
arrays outputs: {'1918400'}
structs Oxygen  run   0.012  compile  0.092
structs Rust    run   0.011  compile  0.166
structs C++     run   0.007  compile  0.221
structs C       run   0.006  compile  0.044
structs Python  run   0.909  compile  0.021
structs outputs: {'99940000'}
lists   Oxygen  run   0.006  compile  0.087
lists   Rust    run   0.011  compile  0.186
lists   C++     run   0.022  compile  0.240
lists   C       run   0.005  compile  0.035
lists   Python  run   0.430  compile  0.021
lists outputs: {'499995000000'}
out-of-bounds Oxygen  exit 101  ['panic: index out of bounds (line 3)']
out-of-bounds Rust    exit 101  ['note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace']
out-of-bounds C++     exit 0  ['0']
out-of-bounds C       exit 0  ['32592']
out-of-bounds Python  exit 1  ['IndexError: list index out of range']
```
