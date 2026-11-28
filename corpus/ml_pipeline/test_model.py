from evaluate import accuracy
from model import fit


def test_fit():
    assert fit([1], 2, 0) == 2


def test_accuracy():
    assert accuracy([1], [2]) == 1.0
