"""Print a receipt for a cart."""

from tinyshop.cart import Cart
from tinyshop.prices import unit_price


def format_receipt(cart: Cart, code: str | None = None) -> str:
    """One line per item, then the total."""
    lines = [f"{qty} x {item:<8} {unit_price(item) * qty:6.2f}" for item, qty in sorted(cart.lines.items())]
    if code:
        lines.append(f"code {code}")
    lines.append(f"{'total':<12} {cart.total(code):6.2f}")
    return "\n".join(lines)
