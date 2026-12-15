"""Indicator options and comparisons for the visible result-form revision."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from dbvisual.app.numeric import aggregate, exact_sum, rounded, to_number
from dbvisual.i18n import t as tr


class Band(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    lower: Decimal
    upper: Decimal
    include_lower: bool = True
    include_upper: bool = False
    color: Literal["green", "orange", "red", "blue", "purple"] = "blue"

    def contains(self, value):
        return (value > self.lower or self.include_lower and value == self.lower) and (
            value < self.upper or self.include_upper and value == self.upper
        )


class Indicator(BaseModel):
    display: Literal["kpi", "gauge", "progress", "trend"] = "kpi"
    unit: str = Field(default="", max_length=40)
    precision: int = Field(default=2, ge=0, le=12)
    lower: Decimal = Decimal(0)
    upper: Decimal = Decimal(100)
    bands: list[Band] = Field(default_factory=list, max_length=32)
    reference: Decimal | None = None
    period: str = ""
    previous: bool = False
    negative: Literal["unavailable", "absolute", "signed"] = "unavailable"

    @model_validator(mode="after")
    def check_ranges(self):
        if self.lower >= self.upper or self.previous and not self.period:
            raise ValueError(tr("workspace.bounds"))
        prior = None
        for b in sorted(self.bands, key=lambda item: item.lower):
            if not self.lower <= b.lower < b.upper <= self.upper:
                raise ValueError(tr("workspace.bounds"))
            if prior and (
                prior.upper > b.lower
                or prior.upper == b.lower
                and prior.include_upper
                and b.include_lower
            ):
                raise ValueError(tr("workspace.overlap"))
            prior = b
        return self

    def format(self, value):
        if value is None:
            return str(tr("workspace.no_value"))
        return f"{rounded(Decimal(value), self.precision):.{self.precision}f} {self.unit}".rstrip()


@dataclass
class Reading:
    value: Decimal | int | None
    reference: Decimal | None
    delta: Decimal | None = None
    percent: Decimal | None = None
    reason: str = ""
    band: Band | None = None
    points: list | None = None
    current: list | None = None
    baseline: list | None = None


def measure(element, rows):
    settings = element.indicator
    field = element.field

    def compute(records):
        values = [r.get(field) for r in records]
        if element.aggregation == "count":
            return sum(v is not None for v in values)
        usable = [v for v in map(to_number, values) if v is not None]
        return aggregate(usable, element.aggregation) if usable else None

    current, baseline = rows, []
    reference = settings.reference
    points = []
    if settings.period:
        groups = {}
        for row in rows:
            if settings.period not in row:
                raise ValueError(tr("workspace.period"))
            stamp = row[settings.period]
            if stamp is not None:
                groups.setdefault(stamp, []).append(row)
        keys = sorted(groups)
        points = [(str(k), compute(groups[k])) for k in keys]
        if settings.previous:
            current = groups[keys[-1]] if keys else []
            baseline = groups[keys[-2]] if len(keys) >= 2 else []
            reference = compute(baseline) if baseline else None
    elif settings.display == "trend":
        points = [(str(i + 1), compute([r])) for i, r in enumerate(rows)]
    value = compute(current)
    reading = Reading(
        value, reference, points=points, current=current, baseline=baseline
    )
    if value is None:
        reading.reason = "no_data"
        return reading
    reading.band = next((b for b in settings.bands if b.contains(value)), None)
    if reference is None:
        reading.reason = "no_reference"
        return reading
    reading.delta = exact_sum([value, Decimal(reference).copy_negate()])
    if reference == 0:
        reading.reason = "zero"
    elif reference < 0 and settings.negative == "unavailable":
        reading.reason = "negative"
    else:
        denominator = abs(reference) if settings.negative == "absolute" else reference
        reading.percent = Decimal(reading.delta) / Decimal(denominator) * 100
    return reading


def export_snapshot(results, timestamp, stale=False):
    """Serialize what was displayed. No additional queries or recomputation."""
    blocks = []
    for r in results:
        reading = r.reading
        entry = dict(
            block=r.element.model_dump(mode="json"),
            source=r.source_name,
            read_at=r.read_at,
            filters=r.filters,
            loaded=r.loaded,
            partial=r.truncated,
            expressions=r.expressions,
            columns=r.fields,
            rows=r.rows,
            value=r.value,
            excluded=r.excluded,
        )
        if reading:
            entry.update(
                reference=reading.reference,
                delta=reading.delta,
                percent=reading.percent,
                reason=reading.reason,
                trend=reading.points,
                status=reading.band.name if reading.band else None,
            )
        if r.plot:
            entry["chart"] = r.plot.option
        blocks.append(entry)
    return json.dumps(
        dict(refreshed=timestamp, stale=stale, blocks=blocks),
        default=str,
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
