def main():
    t = 0
    i = 0
    while i < 50000000:
        t = (t + i * 3 + 7) % 1000003
        i += 1
    print(t)
main()
