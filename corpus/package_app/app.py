"""Command-line entry point."""
from shop.services.billing import total
from shop import models

if __name__ == "__main__":
    print("TOTAL", total([models.Item("pen", 2), models.Item("ink", 3)]))
