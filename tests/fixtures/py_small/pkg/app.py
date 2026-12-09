from pkg.geometry import Circle, square


def total_area(radii):
    return sum(Circle(r).area() for r in radii)


def main():
    print(total_area([1, 2]))
    print(square(3))


if __name__ == "__main__":
    main()
