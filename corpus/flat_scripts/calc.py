"""Arithmetic."""
import utils


def add(a, b):
    return utils.clamp(a + b, -1000, 1000)


def mul(a, b):
    return a * b
