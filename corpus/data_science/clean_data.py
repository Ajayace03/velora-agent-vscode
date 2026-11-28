"""Cleaning steps."""
from load_data import load_sales


def clean(df=None):
    df = load_sales() if df is None else df
    return df.dropna()
