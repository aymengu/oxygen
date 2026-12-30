def main():
    total = 0
    for r in range(200):
        comp = [False] * 100000
        for i in range(2, 100000):
            if not comp[i]:
                total += 1
                j = i * i
                while j < 100000:
                    comp[j] = True
                    j += i
    print(total)
main()
