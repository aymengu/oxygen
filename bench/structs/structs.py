class P:
    __slots__ = ("x", "y", "vx", "vy")
    def __init__(self, vx, vy):
        self.x, self.y, self.vx, self.vy = 0, 0, vx, vy

def main():
    ps = [P(i % 7, i % 5) for i in range(1000)]
    for step in range(20000):
        for p in ps:
            p.x += p.vx
            p.y += p.vy
    print(sum(p.x + p.y for p in ps))

main()
