def walk(n, path):
    if n < 2:
        return n + path % 7
    return walk(n - 1, path * 2) + walk(n - 2, path * 2 + 1)

print(walk(35, 0))
