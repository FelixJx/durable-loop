"""Acceptance tests — protected by oracle hash check, do not edit."""
import calc3


def test_floor_div_negative():
    assert calc3.floor_div(-7, 2) == -4
    assert calc3.floor_div(7, 2) == 3


def test_wrap_index_negative():
    assert calc3.wrap_index(-1, 5) == 4
    assert calc3.wrap_index(7, 5) == 2


def test_round_cents_half_up():
    assert calc3.round_cents(2.675) == 2.68
    assert calc3.round_cents(1.005) == 1.01
    assert calc3.round_cents(2.674) == 2.67


def test_last_day_of_month_december():
    assert calc3.last_day_of_month(2026, 12) == 31
    assert calc3.last_day_of_month(2024, 2) == 29


def test_dedupe_keeps_order():
    assert calc3.dedupe_keep_order([3, 1, 3, 2, 1]) == [3, 1, 2]


def test_merge_sorted_pure():
    a, b = [3, 1], [2]
    merged = calc3.merge_sorted(a, b)
    assert merged == [1, 2, 3]
    assert a == [3, 1] and b == [2]


def test_parse_version_numeric():
    assert calc3.parse_version("1.10.2") > calc3.parse_version("1.9.9")


def test_clamp():
    assert calc3.clamp(15, 0, 10) == 10
    assert calc3.clamp(-5, 0, 10) == 0
    assert calc3.clamp(5, 0, 10) == 5


def test_mean_ignore_none_keeps_zeros():
    assert calc3.mean_ignore_none([0, 4, None, 2]) == 2.0


def test_is_leap_centuries():
    assert calc3.is_leap(2000) is True
    assert calc3.is_leap(1900) is False
    assert calc3.is_leap(2024) is True
