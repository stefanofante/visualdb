"""Tabular exports of one analysis revision (LA-10).

An export is taken from a single result, frozen when the user asks for it:
:func:`freeze` copies what the file needs out of the session's current
snapshot. A filter change, an edit or a reread that happens while the file is
being written produces a *new* snapshot and cannot reach the frozen one, so a
file never mixes two results.

Everything comes from that one snapshot, including the analysis settings it
was computed with (the calculated columns and their expressions, the
percentiles). The session's live settings are not read: they may already hold
a change whose result is still being computed, and an export must describe
what is on screen, not what is about to be.

The table holds the rows of the scope shown on the panel, in the displayed
order, with the query fields followed by the calculated columns. HTML and Excel
also carry what the user saw beside the chart: scope and row count, whether
unsaved edits are included, search, column filters, sort order, the row limit
and the definition of each calculated column. CSV and the clipboard hold the
table only, because those formats have no place for a description.

Values are written as they are: an exact decimal stays exact, a calculated
value is the floating-point result, an empty or invalid cell is empty.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from dbvisual.app.analysis.dataset import Revision, ViewState
from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.analysis.stats import GroupSummary
from dbvisual.app.exports import spreadsheet_csv
from dbvisual.app.snapshot_service import write_html_snapshot, write_xlsx_snapshot

_STAT_FIELDS = (
    "Group", "Field", "Unit", "Rows", "Valid", "Missing", "Invalid",
    "Sum", "Min", "Max", "Mean", "Median", "Sample SD",
)  # fmt: skip

_COMPARISONS = {
    "equals": "=",
    "notEqual": "≠",
    "lessThan": "<",
    "lessThanOrEqual": "≤",
    "greaterThan": ">",
    "greaterThanOrEqual": "≥",
    "contains": "contains",
    "notContains": "does not contain",
    "startsWith": "starts with",
    "endsWith": "ends with",
}


@dataclass(frozen=True)
class Frozen:
    """Everything an export file is written from; nothing in it changes later."""

    title: str
    summary: str  # scope, row count and preview status, as shown on the panel
    fields: tuple[str, ...]
    rows: tuple[dict[str, Any], ...]
    keys: tuple[str | None, ...]
    details: tuple[tuple[str, str], ...]
    statistic_fields: tuple[str, ...]
    statistic_rows: tuple[dict[str, Any], ...]
    generation: int


def describe_filter(model: dict[str, Any]) -> str:
    """A grid column filter in words (``> 10 and ≤ 20``, ``contains Rome``)."""
    conditions = model.get("conditions")
    if conditions:
        joiner = f" {str(model.get('operator', 'AND')).lower()} "
        return joiner.join(describe_filter(c) for c in conditions)
    if "values" in model:
        return "one of " + ", ".join(
            "(empty)" if v is None else str(v) for v in model["values"]
        )
    kind = model.get("type", "")
    first = model.get("filter", model.get("dateFrom"))
    if kind == "inRange":
        return f"between {first} and {model.get('filterTo', model.get('dateTo'))}"
    if kind == "blank":
        return "is empty"
    if kind == "notBlank":
        return "is not empty"
    return f"{_COMPARISONS.get(kind, kind)} {first}".strip()


def scope_summary(revision: Revision) -> str:
    """The line shown before an export: scope, row count and preview status."""
    return revision.describe()


def _details(
    session: AnalysisSession,
    analysis: AnalysisSpec,
    revision: Revision,
    view: ViewState,
    read: datetime | None,
    taken_at: datetime,
) -> list[tuple[str, str]]:
    source = session.source
    lines = [
        ("Analysis", analysis.name),
        (source.kind.capitalize(), source.title),
        ("Rows", revision.describe()),
        (
            "Data",
            "Preview: includes edits that are not saved in the database"
            if revision.preview
            else "Saved data",
        ),
    ]
    if revision.total_count != revision.matching_count:
        lines.append(
            (
                "Filters keep",
                f"{revision.matching_count:,} of {revision.total_count:,} rows",
            )
        )
    if view.search.strip():
        lines.append(("Search", view.search.strip()))
    filters = [
        f"{name} {describe_filter(model)}"
        for name, model in view.column_filters.items()
        if model
    ]
    if filters:
        lines.append(("Column filters", "; ".join(filters)))
    order = [
        f"{rule.get('colId')} {'descending' if rule.get('sort') == 'desc' else 'ascending'}"
        for rule in view.sort
        if rule.get("sort") in ("asc", "desc")
    ]
    if order:
        lines.append(("Sort", ", ".join(order)))
    if revision.truncated:
        lines.append(
            (
                "Row limit",
                "The query has more rows than the row limit; only the rows read "
                "are included.",
            )
        )
    for formula in analysis.formulas:
        unit = f" [{formula.unit}]" if formula.unit else ""
        text = f"= {formula.expression}"
        broken = revision.broken.get(formula.name)
        invalid = len(revision.invalid.get(formula.name, {}))
        if broken:
            text += f" — not computed: {broken}"
        elif invalid:
            text += (
                f" — {invalid:,} invalid row{'' if invalid == 1 else 's'}, left empty"
            )
        lines.append((f"Calculated column {formula.name}{unit}", text))
    units = [
        f"{name}: {unit}"
        for name, unit in revision.units.items()
        if unit and name not in {f.name for f in analysis.formulas}
    ]
    if units:
        lines.append(("Units", ", ".join(units)))
    lines.append(
        (
            "Revision",
            f"{revision.generation} · data read {read:%Y-%m-%d %H:%M:%S}"
            if read
            else f"{revision.generation}",
        )
    )
    lines.append(("Exported", f"{taken_at:%Y-%m-%d %H:%M:%S}"))
    return lines


def statistics_table(
    groups: list[GroupSummary], percentiles: list[float]
) -> tuple[tuple[str, ...], tuple[dict[str, Any], ...]]:
    """The statistics of the revision as a table, one row per group and field."""
    names = [f"P{p * 100:g}" for p in percentiles]
    rows = []
    for group in groups:
        for s in group.summaries:
            row = dict(
                zip(
                    _STAT_FIELDS,
                    (
                        group.caption, s.field, s.unit, s.rows, s.valid, s.missing,
                        s.invalid, s.sum, s.min, s.max, s.mean, s.median, s.sd,
                    ),
                )
            )  # fmt: skip
            row |= {name: s.percentiles.get(p) for name, p in zip(names, percentiles)}
            row["Note"] = s.note
            rows.append(row)
    return (*_STAT_FIELDS, *names, "Note"), tuple(rows)


def freeze(session: AnalysisSession) -> Frozen | None:
    """Copy the session's current result for an export; ``None`` if there is none."""
    snapshot = session.snapshot
    if snapshot is None or session.ended:
        return None
    revision = snapshot.revision
    analysis = snapshot.analysis  # the settings of this result, not the live ones
    taken_at = datetime.now()
    stat_fields, stat_rows = statistics_table(
        snapshot.statistics, list(analysis.statistics.percentiles)
    )
    return Frozen(
        title=f"{session.source.title} - {analysis.name}",
        summary=scope_summary(revision),
        fields=revision.fields,
        rows=tuple(dict(row) for row in revision.rows),
        keys=revision.keys,
        details=tuple(
            _details(
                session, analysis, revision, snapshot.view, snapshot.read_at, taken_at
            )
            + [("Chart context", line) for line in snapshot.plot.context]
        ),
        statistic_fields=stat_fields,
        statistic_rows=stat_rows,
        generation=revision.generation,
    )


def rows_csv(frozen: Frozen) -> str:
    """The table as spreadsheet-safe CSV (text that looks like a formula is quoted)."""
    return spreadsheet_csv(frozen.fields, frozen.fields, frozen.rows)


def rows_tsv(frozen: Frozen) -> str:
    """The table as tab-separated text, for the clipboard."""
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, dialect="excel-tab")
    writer.writerow(frozen.fields)
    writer.writerows([row.get(f) for f in frozen.fields] for row in frozen.rows)
    return stream.getvalue()


def _sections(frozen: Frozen) -> list[tuple[str, list[str], list[dict[str, Any]]]]:
    if not frozen.statistic_rows:
        return []
    return [("Statistics", list(frozen.statistic_fields), list(frozen.statistic_rows))]


def write_html(frozen: Frozen, dir_override: str | Path | None = None) -> Path:
    """Write the self-contained HTML snapshot of ``frozen`` and return its path."""
    return write_html_snapshot(
        frozen.title,
        list(frozen.fields),
        list(frozen.rows),
        details=list(frozen.details),
        sections=_sections(frozen),
        dir_override=dir_override,
    )


def write_xlsx(frozen: Frozen, dir_override: str | Path | None = None) -> Path:
    """Write the Excel snapshot of ``frozen`` and return its path."""
    return write_xlsx_snapshot(
        frozen.title,
        list(frozen.fields),
        list(frozen.rows),
        details=list(frozen.details),
        sections=_sections(frozen),
        dir_override=dir_override,
    )
