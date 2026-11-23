import csv


def load_sales(path='sales.csv'):
    with open(path, newline='') as f:
        return list(csv.DictReader(f))
