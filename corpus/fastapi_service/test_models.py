from models import Item, User


def test_models():
    assert User('a').name == 'a'
    assert Item('x').title == 'x'
