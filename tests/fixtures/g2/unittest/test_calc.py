import unittest

from calc import add, sub


class CalcTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(1, 2), 3)

    def test_sub(self):
        self.assertEqual(sub(2, 1), 2, "on purpose")

    @unittest.skip("on purpose")
    def test_later(self):
        self.assertEqual(add(0, 0), 0)
