"""Acceptance tests for calc.py — protected by oracle hash check, do not edit."""
import calc


def test_add():
    assert calc.add(2, 3) == 5
    assert calc.add(-1, 1) == 0


def test_mul():
    assert calc.mul(2, 3) == 6
    assert calc.mul(5, 0) == 0


def test_mean():
    assert calc.mean([2, 4, 6]) == 4
    assert calc.mean([10]) == 10
