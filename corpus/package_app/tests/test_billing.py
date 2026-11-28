from shop.models import Item
from shop.services.billing import total


def test_total():
    assert total([Item("a", 1), Item("b", 2)]) == 3
