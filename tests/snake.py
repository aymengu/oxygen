#!/usr/bin/env python3
"""Plays examples/snake.og in a real pseudo-terminal: steers to the food, then quits or crashes."""
import os, pty, re, select, signal, sys, tempfile, time

def screen_of(text):
    frame = text.split("\x1b[H")[-1].replace("\r", "").split("\n")
    return [l[1:31] for l in frame if len(l) >= 32 and l[0] == "|" and l[31] == "|"]

def find(rows, ch):
    for y, r in enumerate(rows):
        if ch in r: return r.index(ch), y

def play(cmd, goal, ending, seed=12345):
    pid, fd = pty.fork()
    if pid == 0:
        os.environ["OXY_SEED"] = str(seed)
        os.execvp(cmd[0], cmd)
    buf, out, direction, score, deadline = "", "", "d", 0, time.time() + 90
    moves = {"w": (0, -1), "s": (0, 1), "a": (-1, 0), "d": (1, 0)}
    back = {"w": "s", "s": "w", "a": "d", "d": "a"}
    while time.time() < deadline:
        if not select.select([fd], [], [], 1)[0]: continue
        try: data = os.read(fd, 4096)
        except OSError: break
        if not data: break
        buf += data.decode(); out += data.decode()
        if "(q quits)" not in buf: continue
        frame, buf = buf[:buf.rindex("(q quits)")], ""
        rows = screen_of(frame)
        m = re.findall(r"Score: (\d+)", out)
        score = int(m[-1])
        head, food = find(rows, "@"), find(rows, "*")
        if len(rows) != 16 or not head or not food: continue
        if score >= goal:
            if ending == "q": os.write(fd, b"q")
            continue                      # "crash": keep going straight into the wall
        def safe(k):
            x, y = head[0] + moves[k][0], head[1] + moves[k][1]
            return k != back[direction] and 0 <= x < 30 and 0 <= y < 16 and rows[y][x] != "o"
        def dist(k):
            return abs(head[0] + moves[k][0] - food[0]) + abs(head[1] + moves[k][1] - food[1])
        options = sorted((k for k in moves if safe(k)), key=dist)
        if options and options[0] != direction:
            direction = options[0]
            os.write(fd, direction.encode())
    else:
        os.kill(pid, signal.SIGKILL)
        sys.exit("snake test timed out")
    status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    return status, score, screen_of(out), out

if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "examples", "snake.og"), encoding="utf-8") as f: game = f.read()
    # A slower game: a busy CI machine can keep this script waiting for longer than the game's own 120 ms step.
    if "sleep(120)" not in game: sys.exit("FAIL snake: the game's step is no longer sleep(120): update this test")
    tmp = tempfile.TemporaryDirectory()
    slow = os.path.join(tmp.name, "snake.og")
    with open(slow, "w", encoding="utf-8") as f: f.write(game.replace("sleep(120)", "sleep(300)"))
    cmd = [sys.executable, os.path.join(here, "..", "oxy"), "run", slow]
    for goal, ending in ((10, "q"), (5, "crash")):
        status, score, rows, out = play(cmd, goal, ending)
        print("\n".join(rows))
        over = "Game over!" in out
        ok = status == 0 and score >= goal and over == (ending == "crash") and "panic" not in out
        print(f"{'PASS' if ok else 'FAIL'}: score {score}, ended by {ending}, exit {status}\n")
        if not ok: sys.exit(1)
