"""Descriptive statistics of a result (requirement LA-05).

For the whole scope and per group: row count, valid, missing and invalid counts,
sum, minimum, maximum, mean, median, sample standard deviation and chosen
percentiles.

Rules
    * Missing values (empty cells) are excluded from every numerical aggregate.
    * A cell that holds something that is not a number, or a calculated value
      that could not be computed, is *invalid*: counted apart, never read as 0.
    * With no valid observation every aggregate is ``None`` ("no data"), which
      is different from a measured zero.
    * The sample standard deviation needs at least two valid values.
    * A quantile ``p`` (0..1) is linearly interpolated at position ``(n - 1) p``
      of the sorted values.
    * Integers and decimals stay exact for sum, minimum, maximum and median;
      rounding happens only when a value is displayed.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from dataclasses import dataclass, field
from decimal import Context, Decimal
from typing import Any

from dbvisual.app.analysis.dataset import Revision
from dbvisual.app.numeric import Number, exact_sum, to_number

# Division and square root need a finite precision; 50 digits is far beyond
# anything displayed and keeps NUMERIC(38, x) inputs intact.
_WIDE = Context(prec=50)


def _decimal(value: Number) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(value)


def quantile(ordered: list[Number], p: float) -> Number | None:
    """Quantile ``p`` of already sorted values, interpolated at ``(n - 1) p``."""
    if not ordered:
        return None
    if not 0 <= p <= 1:
        raise ValueError(tr("stats.a_quantile_is_a_fraction_between_0_5c59de"))
    position = _WIDE.multiply(Decimal(len(ordered) - 1), Decimal(str(p)))
    lower = int(position)
    fraction = position - lower
    if fraction == 0 or lower + 1 >= len(ordered):
        return ordered[lower]
    low, high = _decimal(ordered[lower]), _decimal(ordered[lower + 1])
    return _WIDE.add(low, _WIDE.multiply(_WIDE.subtract(high, low), fraction))


def sample_sd(values: list[Number]) -> Decimal | None:
    """Sample standard deviation (n - 1 in the denominator); ``None`` below 2 values."""
    n = len(values)
    if n < 2:
        return None
    mean = _WIDE.divide(_decimal(exact_sum(values)), Decimal(n))
    squares = sum(
        (_WIDE.power(_WIDE.subtract(_decimal(v), mean), 2) for v in values), Decimal(0)
    )
    return _WIDE.sqrt(_WIDE.divide(squares, Decimal(n - 1)))


@dataclass
class Summary:
    """Statistics of one field over one set of rows."""

    field: str
    unit: str = ""
    rows: int = 0  # rows in the set
    valid: int = 0  # numeric observations used
    missing: int = 0  # empty cells
    invalid: int = 0  # non-numeric or uncomputable cells
    sum: Number | None = None
    min: Number | None = None
    max: Number | None = None
    mean: Decimal | None = None
    median: Number | None = None
    sd: Decimal | None = None
    percentiles: dict[float, Number | None] = field(default_factory=dict)

    @property
    def note(self) -> str:
        """Why some figures are absent, in words."""
        if self.valid == 0:
            return tr("ui.15c54ebde777") if self.rows else tr("ui.ce3148e33144")
        if self.valid == 1:
            return tr("ui.c3dec2b9c58a")
        return ""


def summarize(
    values: list[Any],
    *,
    field_name: str = "",
    unit: str = "",
    invalid_rows: set[int] | None = None,
    percentiles: list[float] | None = None,
) -> Summary:
    """Summarise raw cell values; ``invalid_rows`` are indexes known to be invalid."""
    summary = Summary(field=field_name, unit=unit, rows=len(values))
    numbers: list[Number] = []
    for index, value in enumerate(values):
        if invalid_rows and index in invalid_rows:
            summary.invalid += 1
        elif value is None or value == "":
            summary.missing += 1
        else:
            number = to_number(value)
            if number is None:
                summary.invalid += 1
            else:
                numbers.append(number)
    summary.valid = len(numbers)
    summary.percentiles = dict.fromkeys(percentiles or [])
    if not numbers:
        return summary
    ordered = sorted(numbers)
    summary.sum = exact_sum(numbers)
    summary.min, summary.max = ordered[0], ordered[-1]
    summary.mean = _WIDE.divide(_decimal(summary.sum), Decimal(len(numbers)))
    summary.median = quantile(ordered, 0.5)
    summary.sd = sample_sd(numbers)
    summary.percentiles = {p: quantile(ordered, p) for p in percentiles or []}
    return summary


@dataclass
class GroupSummary:
    """The summaries of one group (or of the whole scope when ``key`` is empty)."""

    key: tuple[Any, ...]
    caption: str
    rows: int
    summaries: list[Summary]


def numeric_fields(revision: Revision) -> list[str]:
    """Fields with at least one numeric value: the default set to summarise."""
    names = []
    for name in revision.fields:
        if any(
            to_number(row.get(name)) is not None and not isinstance(row.get(name), str)
            for row in revision.rows
        ):
            names.append(name)
    return names


def summarize_revision(
    revision: Revision,
    fields: list[str] | None = None,
    group_by: list[str] | None = None,
    percentiles: list[float] | None = None,
) -> list[GroupSummary]:
    """Statistics for the whole scope first, then one entry per group.

    Groups are formed from the scope's rows only (group headers and subtotal
    rows of a grouped display are presentation, not data) and are listed in
    order of first appearance, which follows the result's sort.
    """
    fields = fields or numeric_fields(revision)
    group_by = group_by or []

    def block(indexes: list[int], key: tuple[Any, ...], caption: str) -> GroupSummary:
        position = {index: n for n, index in enumerate(indexes)}
        summaries = [
            summarize(
                [revision.rows[i].get(name) for i in indexes],
                field_name=name,
                unit=revision.units.get(name, ""),
                invalid_rows={
                    position[i] for i in revision.invalid.get(name, {}) if i in position
                },
                percentiles=percentiles,
            )
            for name in fields
        ]
        return GroupSummary(key, caption, len(indexes), summaries)

    everything = list(range(revision.count))
    result = [block(everything, (), tr("ui.c32c2c860152"))]
    if group_by:
        groups: dict[tuple[Any, ...], list[int]] = {}
        for index, row in enumerate(revision.rows):
            groups.setdefault(tuple(row.get(name) for name in group_by), []).append(
                index
            )
        for key, indexes in groups.items():
            caption = ", ".join(
                f"{name}: {'(empty)' if value is None else value}"
                for name, value in zip(group_by, key, strict=True)
            )
            result.append(block(indexes, key, caption))
    return result


def display(value: Number | None, decimals: int = 4) -> str:
    """Round for display only; ``None`` (no data) is shown as a dash."""
    if value is None:
        return "–"
    if isinstance(value, int):
        return f"{value:,}"
    rounded = _WIDE.quantize(value, Decimal(1).scaleb(-decimals))
    text = f"{rounded:,f}"
    return text.rstrip("0").rstrip(".") if "." in text else text
