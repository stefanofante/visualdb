"""Trend lines: five fitted models and a trailing moving average (LA-07).

All fits are ordinary least squares, computed here in double precision and
independently of the chart library, so the figures shown can be tested.

=============  =====================  =========================================
model          equation               what is minimised, and the R² scale
=============  =====================  =========================================
linear         y = a + b x            residuals of y; R² on y
logarithmic    y = a + b ln(x)        residuals of y; R² on y; needs x > 0
exponential    y = a e^(b x)          residuals of ln(y); R² on ln(y); needs y > 0
power          y = a x^b              residuals of ln(y) against ln(x); R² on
                                      ln(y); needs x > 0 and y > 0
polynomial     y = c0 + c1 x + ...    residuals of y; R² on y
=============  =====================  =========================================

The exponential and power models are fitted after taking logarithms, the same
convention as spreadsheet trend lines; their residuals are therefore relative,
and R² is reported on the logarithmic scale it was computed on.

Points outside a model's domain are excluded and counted, never clamped. A fit
needs more distinct X values than it has slope parameters; otherwise it is
reported as not available with the reason. R² is undefined when the response has
no variance.

X is a number. For dates the caller passes elapsed time since a stated origin.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

Point = tuple[float, float]


@dataclass
class TrendResult:
    """A fitted trend, or the reason there is none."""

    kind: str
    ok: bool = False
    message: str = ""  # why the trend is not available, or a caveat
    equation: str = ""
    coefficients: list[float] = field(default_factory=list)
    r2: float | None = None
    r2_scale: str = "y"  # the response scale R² refers to
    n: int = 0  # observations used
    excluded: int = 0  # observations outside the model's domain
    excluded_reason: str = ""
    domain: tuple[float, float] | None = None  # X range of the observations used
    points: list[Point] = field(default_factory=list)  # the curve to draw

    def caption(self, show_equation: bool = True, show_r2: bool = True) -> str:
        """Legend text: model, equation, R², sample size and exclusions."""
        if not self.ok:
            return f"{self.kind.replace('_', ' ')}: {self.message}"
        parts = [self.equation] if show_equation and self.equation else []
        if show_r2 and self.kind != "moving_average":
            scale = "" if self.r2_scale == "y" else f" on {self.r2_scale}"
            parts.append(
                f"R²{scale} = {self.r2:.4f}" if self.r2 is not None else "R² undefined"
            )
        parts.append(f"n = {self.n}")
        if self.excluded:
            parts.append(f"{self.excluded} excluded ({self.excluded_reason})")
        return "; ".join(parts)


def _number(value: float) -> str:
    """A compact coefficient for an equation."""
    if value == 0:
        return "0"
    if 1e-3 <= abs(value) < 1e6:
        return f"{value:.6g}"
    return f"{value:.4e}"


def _signed(value: float) -> str:
    return f"{'+' if value >= 0 else '−'} {_number(abs(value))}"


def _r_squared(observed: list[float], fitted: list[float]) -> float | None:
    mean = sum(observed) / len(observed)
    total = sum((y - mean) ** 2 for y in observed)
    if total == 0:
        return None  # a constant response: R² has no meaning
    residual = sum((y - f) ** 2 for y, f in zip(observed, fitted, strict=True))
    return 1 - residual / total


def _least_squares(
    matrix: list[list[float]], target: list[float]
) -> list[float] | None:
    """Solve ``min |A c - y|`` by Householder QR; ``None`` if A is rank deficient.

    QR works on A directly instead of the normal equations A'A, whose condition
    number is the square of A's: it keeps a degree-6 polynomial meaningful.
    """
    rows, cols = len(matrix), len(matrix[0])
    a = [row[:] for row in matrix]
    y = target[:]
    scale = max((abs(v) for row in a for v in row), default=0.0)
    for k in range(cols):
        norm = math.sqrt(sum(a[i][k] ** 2 for i in range(k, rows)))
        if norm <= 1e-12 * max(scale, 1.0):
            return None
        alpha = -norm if a[k][k] > 0 else norm
        v = [0.0] * rows
        v[k] = a[k][k] - alpha
        for i in range(k + 1, rows):
            v[i] = a[i][k]
        vv = sum(x * x for x in v[k:])
        if vv == 0:
            continue
        for j in range(k, cols):
            dot = sum(v[i] * a[i][j] for i in range(k, rows))
            factor = 2 * dot / vv
            for i in range(k, rows):
                a[i][j] -= factor * v[i]
        dot = sum(v[i] * y[i] for i in range(k, rows))
        factor = 2 * dot / vv
        for i in range(k, rows):
            y[i] -= factor * v[i]
    solution = [0.0] * cols
    for k in reversed(range(cols)):
        if abs(a[k][k]) <= 1e-12 * max(scale, 1.0):
            return None
        solution[k] = (
            y[k] - sum(a[k][j] * solution[j] for j in range(k + 1, cols))
        ) / a[k][k]
    return solution


def _curve(function, low: float, high: float, steps: int = 60) -> list[Point]:
    if low == high:
        return [(low, function(low))]
    return [
        (x, function(x))
        for x in (low + (high - low) * i / steps for i in range(steps + 1))
    ]


def _clean(points: list[tuple[float | None, float | None]]) -> list[Point]:
    return [
        (float(x), float(y))
        for x, y in points
        if x is not None
        and y is not None
        and math.isfinite(float(x))
        and math.isfinite(float(y))
    ]


def fit(
    kind: str,
    points: list[tuple[float | None, float | None]],
    *,
    degree: int = 2,
    period: int = 3,
) -> TrendResult:
    """Fit ``kind`` to ``(x, y)`` points; missing and non-finite points are dropped."""
    data = _clean(points)
    if kind == "moving_average":
        return moving_average(data, period)
    result = TrendResult(kind=kind)

    needs_x = kind in ("logarithmic", "power")
    needs_y = kind in ("exponential", "power")
    usable = [
        (x, y) for x, y in data if (not needs_x or x > 0) and (not needs_y or y > 0)
    ]
    result.excluded = len(data) - len(usable)
    if result.excluded:
        reason = [n for n, needed in (("x ≤ 0", needs_x), ("y ≤ 0", needs_y)) if needed]
        result.excluded_reason = " or ".join(reason)
    result.n = len(usable)
    parameters = degree + 1 if kind == "polynomial" else 2
    distinct = len({x for x, _y in usable})
    if kind not in ("linear", "logarithmic", "exponential", "power", "polynomial"):
        result.message = "unknown trend type."
        return result
    if distinct < parameters:
        result.message = (
            f"needs at least {parameters} distinct X values "
            f"({distinct} available{', after exclusions' if result.excluded else ''})."
        )
        return result

    xs = [x for x, _y in usable]
    ys = [y for _x, y in usable]
    result.domain = (min(xs), max(xs))
    low, high = result.domain
    tx = [math.log(x) for x in xs] if needs_x else xs
    ty = [math.log(y) for y in ys] if needs_y else ys

    if kind == "polynomial":
        # Centre and scale X so the powers stay comparable in size.
        centre = (low + high) / 2
        half = (high - low) / 2 or 1.0
        u = [(x - centre) / half for x in xs]
        solution = _least_squares([[v**p for p in range(degree + 1)] for v in u], ys)
        if solution is None:
            result.message = (
                "the X values do not determine this polynomial (rank deficient)."
            )
            return result

        def function(x: float) -> float:
            v = (x - centre) / half
            return sum(c * v**p for p, c in enumerate(solution))

        # Coefficients in X itself, for the equation shown to the user.
        coefficients = [0.0] * (degree + 1)
        for p, c in enumerate(solution):
            for k in range(p + 1):
                coefficients[k] += c * math.comb(p, k) * (-centre) ** (p - k) / half**p
        result.coefficients = coefficients
        terms = [_number(coefficients[0])]
        for power, c in enumerate(coefficients[1:], 1):
            terms.append(f"{_signed(c)} x{'' if power == 1 else '^' + str(power)}")
        result.equation = "y = " + " ".join(terms)
        fitted = [function(x) for x in xs]
        result.r2 = _r_squared(ys, fitted)
    else:
        solution = _least_squares([[1.0, v] for v in tx], ty)
        if solution is None:
            result.message = "the X values do not determine a slope."
            return result
        a, b = solution
        fitted = [a + b * v for v in tx]
        result.r2 = _r_squared(ty, fitted)
        if kind == "linear":
            result.coefficients = [a, b]
            result.equation = f"y = {_number(b)} x {_signed(a)}"

            def function(x: float) -> float:
                return a + b * x

        elif kind == "logarithmic":
            result.coefficients = [a, b]
            result.equation = f"y = {_number(b)} ln(x) {_signed(a)}"

            def function(x: float) -> float:
                return a + b * math.log(x)

        elif kind == "exponential":
            result.coefficients = [math.exp(a), b]
            result.equation = f"y = {_number(math.exp(a))} e^({_number(b)} x)"
            result.r2_scale = "ln(y)"

            def function(x: float) -> float:
                return math.exp(a + b * x)

        else:  # power
            result.coefficients = [math.exp(a), b]
            result.equation = f"y = {_number(math.exp(a))} x^{_number(b)}"
            result.r2_scale = "ln(y)"

            def function(x: float) -> float:
                return math.exp(a) * x**b

    try:
        result.points = _curve(function, low, high)
    except (OverflowError, ValueError):
        result.message = "the fitted curve overflows on this X range."
        return result
    result.ok = True
    return result


def moving_average(points: list[Point], period: int) -> TrendResult:
    """Trailing mean of the last ``period`` observations, in the order given.

    The first value belongs to the ``period``-th observation: there is no
    average before a full window exists. The period counts observations, not
    X units; the caller supplies the points already ordered.
    """
    result = TrendResult(kind="moving_average", n=len(points))
    if period < 2:
        result.message = "the period must be at least 2 observations."
        return result
    if len(points) < period:
        result.message = (
            f"needs at least {period} observations ({len(points)} available)."
        )
        return result
    window = sum(y for _x, y in points[:period])
    result.points.append((points[period - 1][0], window / period))
    for index in range(period, len(points)):
        window += points[index][1] - points[index - period][1]
        result.points.append((points[index][0], window / period))
    xs = [x for x, _y in points]
    result.domain = (min(xs), max(xs))
    result.equation = f"moving average of {period} observations"
    result.ok = True
    return result
