"""Typed comparisons shared by spreadsheet checks and reconciliation."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, localcontext

MISSING = object()


def numeric(x):
    return type(x) in (int, float, Decimal)


@dataclass(frozen=True)
class Difference:
    status: str
    delta: Decimal | None = None
    tolerance: Decimal | None = None


def compare(reference, observed, absolute=0, relative=0):
    a, b = Decimal(str(absolute)), Decimal(str(relative))
    if any(not t.is_finite() or t < 0 for t in (a, b)):
        raise ValueError("tolerance")
    if reference is MISSING:
        return Difference("missing-reference")
    if observed is MISSING:
        return Difference("missing")
    if any(
        numeric(x) and not Decimal(str(x)).is_finite() for x in (reference, observed)
    ):
        return Difference("non-finite")
    if numeric(reference) and numeric(observed):
        r, v = Decimal(str(reference)), Decimal(str(observed))
        with localcontext() as ctx:
            ctx.prec = max(
                76,
                len(r.as_tuple().digits) + len(b.as_tuple().digits) + 1,
                max(v.adjusted(), r.adjusted())
                - min(v.as_tuple().exponent, r.as_tuple().exponent)
                + 2,
            )
            limit = max(a, b * abs(r))
            return Difference(
                "match" if abs(v - r) <= limit else "different", v - r, limit
            )
    if type(reference) is not type(observed):
        return Difference("type")
    return Difference("match" if reference == observed else "different")
