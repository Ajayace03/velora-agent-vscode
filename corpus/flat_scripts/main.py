"""Entry point for the calculator homework."""
import utils
from helpers import greet
from calc import add, mul


if __name__ == "__main__":
    print(greet("class"), add(2, 3), mul(2, 3), utils.clamp(15, 0, 10))
