"""The command line: ``python -m tinyshop apple:3 bread SAVE10``."""

import sys

from tinyshop.cart import Cart
from tinyshop.receipt import format_receipt


def parse_item(arg: str) -> tuple[str, int]:
    """``apple:3`` is three apples; ``apple`` is one."""
    item, _, qty = arg.partition(":")
    return item, int(qty or 1)


def main(argv: list[str] | None = None) -> int:
    """Fill a cart from the arguments and print its receipt. An argument in capitals is a discount code."""
    args = sys.argv[1:] if argv is None else argv
    cart = Cart()
    code = None
    for arg in args:
        if arg.isupper():
            code = arg
        else:
            cart.add(*parse_item(arg))
    print(format_receipt(cart, code))
    return 0
