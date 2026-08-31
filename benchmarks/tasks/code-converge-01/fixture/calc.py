"""Tiny calculator module. Contains 3 seeded bugs (see ../patches.json)."""


def add(a, b):
    return a - b  # BUG-1: should be a + b


def mul(a, b):
    return a + b  # BUG-2: should be a * b


def mean(xs):
    if not xs:
        raise ValueError("mean of empty sequence")
    return sum(xs) / (len(xs) + 1)  # BUG-3: should be len(xs)
