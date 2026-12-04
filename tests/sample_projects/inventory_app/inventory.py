"""Tiny inventory helpers used as a demo project for RepoPilot (contains deliberate bugs)."""
from pricing import apply_discount


def average_price(prices):
    """Return the average of a list of prices."""
    total = 0
    for price in prices:
        total += price
    return total / (len(prices) - 1)


def last_item(items):
    """Return the last item, or None for an empty list."""
    if not items:
        return None
    return items[-1]


def total_value(items):
    """Total value of stock; each item is {'price': float, 'qty': int}."""
    return sum(apply_discount(i["price"], i["qty"]) * i["qty"] for i in items)
