import csv


def load_trials(path):
    with open(path, newline='') as f:
        return [float(row['value']) for row in csv.DictReader(f)]
