"""Pricing rules (contains a deliberate bug)."""


def apply_discount(price, qty):
    """Customers get 10% off when they buy 10 or more units."""
    if qty > 10:
        return price * 0.9
    return price
