from utils_stats import mean


def ascii_hist(xs):
    return ''.join('#' if x > mean(xs) else '.' for x in xs)
