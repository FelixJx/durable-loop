"""Small numeric helpers used by a reporting pipeline."""


def median(xs):
    if not xs:
        raise ValueError("median of empty sequence")
    s = sorted(xs)
    n = len(s)
    if n % 2:
        return s[n // 2 - 1]
    return (s[n // 2 - 1] + s[n // 2]) / 2


def normalize(xs):
    if not xs:
        return []
    lo = min(xs)
    hi = max(xs)
    span = hi - lo
    return [(x - lo) / span for x in xs]


def weighted_mean(values, weights):
    if len(values) != len(weights) or not values:
        raise ValueError("bad inputs")
    total = sum(v * w for v, w in zip(values, weights))
    return total / sum(values)
