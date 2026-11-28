from .rules import RULES
from util import text


def run(word):
    return [text.shout(word) for _ in RULES]
