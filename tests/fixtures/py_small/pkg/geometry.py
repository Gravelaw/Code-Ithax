"""Shapes."""

PI = 3.14159


def square(x):
    return x * x


class Circle:
    """A circle."""

    def __init__(self, r):
        self.r = r

    def area(self):
        return PI * square(self.r)

    def describe(self):
        return f"circle {self.area()}"
