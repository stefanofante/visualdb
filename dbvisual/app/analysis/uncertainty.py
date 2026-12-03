"""Uncertainty of plotted values: supplied intervals and replicate statistics (LA-08).

Two different things are kept apart:

* **Supplied uncertainty** - what the user states about each value: a fixed
  amount, a percentage of the magnitude, one or two uncertainty columns, or
  explicit lower and upper endpoints. :func:`interval` turns it into endpoints.
* **Replicate dispersion** - computed from repeated observations of the same
  group: the sample standard deviation, the standard error of the mean, or a
  two-sided confidence interval for the mean using Student's t with ``n - 1``
  degrees of freedom. :func:`replicate_interval` computes it.

Nothing is inferred: an absent uncertainty is absent, not zero, and the number
of decimals of a value says nothing about its precision. A single replicate
keeps its point and gets no statistical interval, with the reason stated.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import math
from dataclasses import dataclass
from typing import Any

from dbvisual.app.numeric import to_number

METHOD_LABELS = {
    "fixed": tr("uncertainty.328a2e5df252"),
    "percent": tr("uncertainty.b4e361083990"),
    "column": tr("uncertainty.fbe925bb75ce"),
    "columns": tr("uncertainty.c255ad5c48ef"),
    "bounds": tr("uncertainty.e5f3896e0083"),
    "sd": tr("uncertainty.ea1ccacbc140"),
    "sem": tr("uncertainty.1e8b95a4c4f3"),
    "ci": tr("uncertainty.10ee7d01c050"),
}


@dataclass
class Interval:
    """Endpoints around a value, or why there are none."""

    lower: float | None = None
    upper: float | None = None
    reason: str = ""  # set when the interval is unavailable or invalid

    @property
    def ok(self) -> bool:
        return self.lower is not None and self.upper is not None


def _float(value: Any) -> float | None:
    number = to_number(value)
    return None if number is None else float(number)


def interval(
    kind: str,
    value: float | None,
    *,
    amount: float | None = None,
    minus: Any = None,
    plus: Any = None,
    lower: Any = None,
    upper: Any = None,
) -> Interval:
    """Endpoints for a supplied uncertainty of ``kind`` around ``value``.

    ``minus``/``plus``/``lower``/``upper`` are the cell values of the fields the
    analysis names. Negative magnitudes and endpoints that do not enclose the
    value are rejected with a reason instead of being drawn.
    """
    if value is None:
        return Interval(reason="no value")
    if kind == "fixed":
        if amount is None:
            return Interval(reason="no amount given")
        if amount < 0:
            return Interval(reason="the amount is negative")
        return Interval(value - amount, value + amount)
    if kind == "percent":
        if amount is None:
            return Interval(reason="no percentage given")
        if amount < 0:
            return Interval(reason="the percentage is negative")
        extent = abs(value) * amount / 100
        return Interval(value - extent, value + extent)
    if kind in ("column", "columns"):
        low = _float(minus)
        high = low if kind == "column" else _float(plus)
        if low is None or high is None:
            return Interval(reason="uncertainty missing")  # never read as zero
        if low < 0 or high < 0:
            return Interval(reason="negative uncertainty")
        return Interval(value - low, value + high)
    if kind == "bounds":
        low, high = _float(lower), _float(upper)
        if low is None or high is None:
            return Interval(reason="endpoint missing")
        if low > high:
            return Interval(reason="lower endpoint above upper endpoint")
        if not low <= value <= high:
            return Interval(reason="endpoints do not enclose the value")
        return Interval(low, high)
    return Interval(reason="no uncertainty")


# -- Student's t ---------------------------------------------------------------


def _log_gamma(x: float) -> float:
    return math.lgamma(x)


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction of the incomplete beta function (modified Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 400):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > tiny else tiny)
        c = 1.0 + aa / c
        c = c if abs(c) > tiny else tiny
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 1e-15:
            break
    return h


def _regularized_beta(a: float, b: float, x: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(
        _log_gamma(a + b)
        - _log_gamma(a)
        - _log_gamma(b)
        + a * math.log(x)
        + b * math.log(1.0 - x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1.0 - front * _beta_continued_fraction(b, a, 1.0 - x) / b


def t_cdf(t: float, df: int) -> float:
    """Cumulative distribution of Student's t with ``df`` degrees of freedom."""
    x = df / (df + t * t)
    tail = 0.5 * _regularized_beta(df / 2.0, 0.5, x)
    return 1.0 - tail if t >= 0 else tail


def t_critical(level: float, df: int) -> float:
    """Two-sided critical value: ``P(|T| <= t) = level`` (e.g. 0.95, df 2 -> 4.3027)."""
    if not 0 < level < 1:
        raise ValueError(
            tr("uncertainty.the_confidence_level_is_a_fraction_between_773937")
        )
    if df < 1:
        raise ValueError(tr("uncertainty.at_least_one_degree_of_freedom_is_3359aa"))
    target = 0.5 + level / 2.0
    low, high = 0.0, 1.0
    while t_cdf(high, df) < target:
        high *= 2.0
    for _ in range(200):
        middle = (low + high) / 2.0
        if t_cdf(middle, df) < target:
            low = middle
        else:
            high = middle
        if high - low < 1e-13 * max(1.0, high):
            break
    return (low + high) / 2.0


@dataclass
class Replicates:
    """Mean and dispersion of the valid replicates of one group."""

    n: int
    mean: float | None = None
    sd: float | None = None  # sample standard deviation
    sem: float | None = None  # standard error of the mean
    half_width: float | None = None  # of the interval asked for
    method: str = ""
    reason: str = ""  # why no interval is available

    @property
    def interval(self) -> Interval:
        if self.mean is None or self.half_width is None:
            return Interval(reason=self.reason or "no interval")
        return Interval(self.mean - self.half_width, self.mean + self.half_width)


def replicate_interval(values: list[Any], kind: str, level: float = 0.95) -> Replicates:
    """Mean of the valid ``values`` with the interval ``kind`` (sd, sem or ci).

    Missing and non-numeric values are not replicates. With one replicate the
    mean is its value and there is no interval.
    """
    numbers = [n for n in (_float(v) for v in values) if n is not None]
    n = len(numbers)
    result = Replicates(n=n, method=METHOD_LABELS.get(kind, kind))
    if kind == "ci":
        result.method = f"{level:.0%} " + result.method
    if n == 0:
        result.reason = "no valid replicate"
        return result
    result.mean = math.fsum(numbers) / n
    if n < 2:
        result.reason = "a single replicate has no dispersion"
        return result
    result.sd = math.sqrt(math.fsum((v - result.mean) ** 2 for v in numbers) / (n - 1))
    result.sem = result.sd / math.sqrt(n)
    if kind == "sd":
        result.half_width = result.sd
    elif kind == "sem":
        result.half_width = result.sem
    elif kind == "ci":
        result.half_width = t_critical(level, n - 1) * result.sem
    else:
        result.reason = "not a replicate method"
    return result


def sensitivity(
    expression_values,
    lower: float,
    upper: float,
    points: int,
) -> list[tuple[float, float | None, str]]:
    """Evaluate ``expression_values(x)`` on ``points`` evenly spaced inputs.

    ``expression_values`` returns the output for one input value, or raises
    ``ValueError`` with the reason. Returns ``(input, output or None, reason)``
    for each point: an invalid point is kept, marked, never interpolated.
    """
    results: list[tuple[float, float | None, str]] = []
    for index in range(points):
        x = lower + (upper - lower) * index / (points - 1)
        try:
            y = expression_values(x)
            results.append(
                (x, None if y is None else float(y), "" if y is not None else "missing")
            )
        except ValueError as exc:
            results.append((x, None, str(exc)))
    return results
