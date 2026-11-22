"""Settings."""
import os


class settings:
    DEBUG = os.getenv("DEBUG") == "1"
