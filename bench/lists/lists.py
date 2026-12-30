def main():
    total = 0
    for r in range(100):
        xs = []
        for i in range(100000):
            xs.append(i)
        while xs:
            total += xs.pop()
    print(total)

main()
