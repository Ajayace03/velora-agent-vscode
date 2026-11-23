from helpers import double


def test_double():
    assert double(2) == 4


def test_known_failure():
    assert double(2) == 5
