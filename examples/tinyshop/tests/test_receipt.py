from tinyshop.cart import Cart
from tinyshop.receipt import format_receipt


def test_receipt_total() -> None:
    cart = Cart()
    cart.add("cheese")
    assert format_receipt(cart).splitlines()[-1].endswith("4.75")
