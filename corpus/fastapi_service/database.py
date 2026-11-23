import os

DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///app.db')


def get_session():
    return DATABASE_URL
