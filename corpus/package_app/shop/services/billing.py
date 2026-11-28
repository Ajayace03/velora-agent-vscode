"""Billing."""
from ..models import Item


def total(items: list[Item]) -> int:
    return sum(i.price for i in items)
