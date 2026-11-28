import pickle


def fit(xs, epochs, seed):
    return sum(xs) * epochs + seed


def predict(xs):
    return [x + 1 for x in xs]


def save(obj, path='model.pkl'):
    with open(path, 'wb') as f:
        pickle.dump(obj, f)
