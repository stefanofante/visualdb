"""Exact arithmetic for totals, subtotals and chart aggregates.

Amounts read from ``NUMERIC``/``DECIMAL`` columns arrive as :class:`~decimal.Decimal`.
Converting them to ``float`` before adding loses cents on large values
(``1000000000000000.01 - 1000000000000000.00`` becomes ``0.0``), so aggregation
keeps integers and decimals exact and leaves any conversion to ``float`` to the
code that draws a chart.
"""

from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

Number = int | Decimal
Agg = Literal["sum", "avg", "count", "min", "max"]


def to_number(value: Any) -> Number | None:
    """Return ``value`` as an exact number, or ``None`` when it is not one.

    Booleans, blanks, non-numeric text and non-finite values (``NaN``,
    ``Infinity``) are not numbers. A ``float`` is taken at its shortest
    round-trip representation, so ``0.1 + 0.2`` totals ``0.3``.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return Decimal(repr(value)) if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return value if value.is_finite() else None
    if isinstance(value, str):
        try:
            number = Decimal(value.strip())
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    return None


def aggregate(values: list[Number], agg: Agg) -> Number:
    """Aggregate already-numeric ``values``; an empty list totals ``0``."""
    if agg == "count":
        return len(values)
    if not values:
        return 0
    if agg == "sum":
        return sum(values)
    if agg == "avg":
        return Decimal(sum(values)) / len(values)
    if agg == "min":
        return min(values)
    return max(values)
