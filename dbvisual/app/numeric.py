"""Exact arithmetic for totals, subtotals and chart aggregates.

Amounts read from ``NUMERIC``/``DECIMAL`` columns arrive as :class:`~decimal.Decimal`.
Two things silently lose digits and are avoided here:

* converting to ``float`` before adding (15-16 significant digits);
* Python's default decimal context, which rounds every *result* to 28
  significant digits. ``sum()`` starts from ``0``, so even
  ``0 + Decimal("1000000000000000000000000000.01")`` already drops the cents
  of a ``NUMERIC(38, 2)`` value.

Sums are therefore computed in a context wide enough to be exact, and a value is
turned into ``float`` only by the code that draws a chart. For values that a
``float`` cannot hold, :func:`plain_number` gives display and spreadsheet code a
way to keep the exact digits as text.

SQLite has no exact decimal type: it stores ``NUMERIC`` values as 8-byte floats,
so amounts beyond 15 significant digits are already rounded in the file.
"""

from __future__ import annotations

import math
from decimal import MAX_EMAX, MAX_PREC, MIN_EMIN, Context, Decimal, InvalidOperation
from typing import Any, Literal

Number = int | Decimal
Agg = Literal["sum", "avg", "count", "min", "max"]

# No rounding: additions return every digit of the mathematical result.
_EXACT = Context(prec=MAX_PREC, Emax=MAX_EMAX, Emin=MIN_EMIN)
# Digits kept after the significant digits of a sum when it is divided (avg).
_AVG_EXTRA_DIGITS = 12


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
            number = _EXACT.create_decimal(value.strip())
        except InvalidOperation:
            return None
        return number if number.is_finite() else None
    return None


def exact_sum(values: list[Number]) -> Number:
    """Add ``values`` without rounding; integers alone give an integer."""
    whole = 0
    fractional: Decimal | None = None
    for value in values:
        if isinstance(value, int):
            whole += value
        elif fractional is None:
            fractional = value
        else:
            fractional = _EXACT.add(fractional, value)
    if fractional is None:
        return whole
    return _EXACT.add(fractional, Decimal(whole))


def aggregate(values: list[Number], agg: Agg) -> Number:
    """Aggregate already-numeric ``values``; an empty list totals ``0``.

    ``sum``, ``min`` and ``max`` are exact. ``avg`` is the exact sum divided
    with 12 digits more than the sum itself has, which is exact whenever the
    quotient terminates within them.
    """
    if agg == "count":
        return len(values)
    if not values:
        return 0
    if agg == "sum":
        return exact_sum(values)
    if agg == "avg":
        total = Decimal(exact_sum(values))
        digits = len(total.as_tuple().digits) + _AVG_EXTRA_DIGITS
        return Context(prec=max(digits, 28)).divide(total, Decimal(len(values)))
    if agg == "min":
        return min(values)
    return max(values)


def rounded(value: Number, places: int) -> Number:
    """Round to ``places`` decimals without the 28-digit limit of ``round()``."""
    if isinstance(value, int):
        return value
    return _EXACT.quantize(value, Decimal(1).scaleb(-places))


# A 64-bit float keeps 15 significant decimal digits and counts integers
# exactly up to 2**53.
_FLOAT_DIGITS = 15


def plain_number(value: Any) -> Any:
    """Return ``value`` unchanged if a ``float`` shows it faithfully, else as text.

    Browsers (JSON) and spreadsheets store numbers as 64-bit floats. A number
    with more than 15 significant digits, or of magnitude 10**15 and above,
    would be rounded or shown in scientific notation on the way; its exact
    digits are kept by sending plain decimal text instead. Non-numeric values
    pass through.
    """
    if isinstance(value, bool) or not isinstance(value, (int, Decimal)):
        return value
    if isinstance(value, int):
        return value if abs(value) <= 2**53 else str(value)
    if not value.is_finite():
        return str(value)
    if value == 0:
        return value
    digits = value.as_tuple().digits
    significant = len(digits)
    while significant > 1 and digits[significant - 1] == 0:
        significant -= 1
    if significant <= _FLOAT_DIGITS and value.adjusted() < _FLOAT_DIGITS:
        return value
    return format(value, "f")


def browser_value(value: Any) -> Any:
    """JSON-safe display value. Keep the typed original for saving and exports."""
    from datetime import date, time

    if isinstance(value, (date, time)):
        return value.isoformat()
    value = plain_number(value)
    if isinstance(value, Decimal):
        number = float(value)
        return value if Decimal(str(number)) == value else str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def browser_row(row: dict[str, Any]) -> dict[str, Any]:
    return {key: browser_value(value) for key, value in row.items()}
