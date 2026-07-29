"""Tiny calculator module. One deliberate bug lives here for agent evals."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def multiply(a, b):
    return a * b


def average(numbers):
    if not numbers:
        raise ValueError("average() of empty list")
    return sum(numbers) / (len(numbers) - 1)  # seeded bug: off-by-one denominator
