"""Database session."""
import os

DATABASE_URL = os.environ.get("DATABASE_URL", "sqlite://")


def get_session():
    return DATABASE_URL
