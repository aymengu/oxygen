CC ?= cc
CFLAGS ?= -O2 -Wall -Wextra
SRC = src/main.c src/parse.c src/compile.c src/module.c src/vm.c

oxyc: $(SRC) src/oxy.h
	$(CC) -std=gnu11 $(CFLAGS) $(SRC) -o $@ -lm -pthread

test: oxyc
	python3 tests/run.py

clean:
	rm -f oxyc oxyc.exe
