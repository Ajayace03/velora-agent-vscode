from prep import clean


def summarize(rows):
    rows = clean(rows)
    return {'n': len(rows)}
