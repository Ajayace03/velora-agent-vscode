from model import predict


def accuracy(xs, ys):
    return sum(p == y for p, y in zip(predict(xs), ys)) / len(ys)
