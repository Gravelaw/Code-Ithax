"""A shopping cart."""

from tinyshop.prices import apply_discount, unit_price


class Cart:
    """Items and how many of each."""

    def __init__(self) -> None:
        self.lines: dict[str, int] = {}

    def add(self, item: str, qty: int = 1) -> None:
        """Put ``qty`` of ``item`` in the cart."""
        unit_price(item)  # an unknown item fails here, not at the till
        self.lines[item] = self.lines.get(item, 0) + qty

    def subtotal(self) -> float:
        """The price of everything in the cart."""
        return round(sum(unit_price(item) * qty for item, qty in self.lines.items()), 2)

    def total(self, code: str | None = None) -> float:
        """The subtotal, with the discount ``code`` applied if there is one."""
        if code is None:
            return self.subtotal()
        return apply_discount(self.subtotal(), code)
