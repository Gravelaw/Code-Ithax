from tinyshop.cart import Cart
from tinyshop.prices import apply_discount


def test_subtotal() -> None:
    cart = Cart()
    cart.add("apple", 3)
    cart.add("bread")
    assert cart.subtotal() == 3.70


def test_discount() -> None:
    assert apply_discount(10.0, "SAVE10") == 9.0


def test_total_no_code() -> None:
    cart = Cart()
    cart.add("milk", 2)
    assert cart.total() == cart.subtotal() == 2.20
