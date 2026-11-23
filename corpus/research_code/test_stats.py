from utils_stats import mean, stdev


def test_mean():
    assert mean([1, 3]) == 2


def test_stdev():
    assert stdev([2, 2]) == 0
