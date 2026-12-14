"""The price list and the discount codes."""

PRICES = {"apple": 0.50, "bread": 2.20, "cheese": 4.75, "milk": 1.10}

DISCOUNTS = {"SAVE10": 0.10, "HALF": 0.50}


def unit_price(item: str) -> float:
    """The price of one ``item``."""
    return PRICES[item]


def apply_discount(total: float, code: str) -> float:
    """``total`` after the discount that ``code`` gives."""
    rate = DISCOUNTS[code]
    return round(total * (1 - rate), 2)
