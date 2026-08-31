"""Acceptance tests — protected by oracle hash check, do not edit."""
import calc2


def test_median_odd():
    assert calc2.median([5, 1, 3]) == 3


def test_median_even():
    assert calc2.median([1, 2, 3, 4]) == 2.5


def test_normalize_regular():
    assert calc2.normalize([0, 5, 10]) == [0.0, 0.5, 1.0]


def test_normalize_constant():
    assert calc2.normalize([7, 7, 7]) == [0.0, 0.0, 0.0]


def test_weighted_mean():
    assert calc2.weighted_mean([10, 20], [3, 1]) == 12.5
