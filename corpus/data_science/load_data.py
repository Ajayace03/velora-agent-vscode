"""Load raw sales data."""
import pandas as pd


def load_sales(path="sales.csv"):
    return pd.read_csv(path)
