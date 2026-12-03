"""One filtered, ordered, scoped result for every consumer (LA-02, LA-03).

The grid, the statistics, the chart, the notebook and every export must agree on
*which rows* they are looking at. This module is the single place where that is
decided. :func:`build_revision` applies, always in this order:

1. **draft overlay** - the editor's unsaved inserts, edits and deletes are laid
   over the committed rows, so a row whose edit moves it across a filter or a
   group is judged by its edited values;
2. **calculated columns** - computed on the overlaid rows, so they can be
   filtered, sorted and charted like any other field;
3. **filters** - the search box and the per-column filters of the grid;
4. **sort** - the grid's sort model;
5. **scope** - all matching rows, those of the displayed page, or the selected
   ones (always a subset of the matching rows, in their order).

The outcome is an immutable :class:`Revision` with a generation number. A view
only ever installs a revision newer than the one it shows, which is how a slow
query can never overwrite the answer to a later request.

Filters and sort arrive in AG Grid's own model format (what ``getFilterModel``
and the column state return), so the analysis follows exactly what the user set
in the grid. Text matching is case-insensitive and blank cells sort first, as in
the grid.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from dbvisual.app.analysis.fields import Computed, compute
from dbvisual.app.analysis.model import FormulaField, Scope
from dbvisual.app.numeric import to_number

# Prefix of the key given to a draft row that has no database key yet.
NEW_ROW = "new:"


def key_part(value: Any) -> Any:
    """A JSON-safe, type-preserving form of one key value."""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return value


def row_key(row: dict[str, Any], key_fields: list[str]) -> str | None:
    """Canonical text of a row's key (``'[7]'``, ``'["A",2]'``), or ``None``.

    JSON keeps the type of each part, so the integer 7 and the text "7" are
    different keys, and a composite key cannot be confused with another split.
    A row with an incomplete key has no key.
    """
    if not key_fields:
        return None
    parts = [key_part(row.get(name)) for name in key_fields]
    if any(part is None for part in parts):
        return None
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


@dataclass(frozen=True)
class Draft:
    """Unsaved editor changes, by canonical row key."""

    updated: dict[str, dict[str, Any]] = field(default_factory=dict)
    inserted: tuple[dict[str, Any], ...] = ()
    deleted: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.updated or self.inserted or self.deleted)


@dataclass(frozen=True)
class ViewState:
    """What the user set in the editor: search, grid filters, sort, selection."""

    search: str = ""
    column_filters: dict[str, Any] = field(default_factory=dict)
    sort: tuple[dict[str, Any], ...] = ()
    selected_keys: frozenset[str] = frozenset()
    page_keys: frozenset[str] | None = None  # None: the page is the whole result
    scope: Scope = "all"


@dataclass(frozen=True)
class Revision:
    """An immutable result: the rows of the chosen scope and how they were obtained."""

    generation: int
    fields: tuple[str, ...]  # query fields followed by calculated columns
    rows: tuple[dict[str, Any], ...]  # rows of the scope, in display order
    keys: tuple[str | None, ...]  # canonical key of each row (None if keyless)
    scope: Scope
    matching_count: int  # rows passing the filters, whatever the scope
    total_count: int  # rows before filtering (after the draft overlay)
    preview: bool  # includes unsaved editor changes
    truncated: bool  # the committed result stopped at its row limit
    units: dict[str, str] = field(default_factory=dict)
    invalid: dict[str, dict[int, str]] = field(default_factory=dict)  # by row index
    broken: dict[str, str] = field(default_factory=dict)
    stable_keys: bool = False  # every row has a distinct key

    @property
    def count(self) -> int:
        return len(self.rows)

    def describe(self) -> str:
        """The scope and count shown beside every chart and before every export."""
        from dbvisual.i18n import source_text, t

        label = source_text(
            {
                "all": "All filtered rows",
                "page": "Current page",
                "selected": "Selected rows",
            }[self.scope]
        )
        text = t(
            "scope.row" if self.count == 1 else "scope.rows",
            scope=label,
            count=self.count,
        )
        if self.scope != "all":
            text += t("scope.matching", count=self.matching_count)
        if self.preview:
            text += t("scope.preview")
        if self.truncated:
            text += t("scope.limited")
        return text


# -- filters ------------------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _blank(value: Any) -> bool:
    return value is None or value == ""


def _as_date(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.strip().replace(" ", "T", 1))
        except ValueError:
            return None
    return None


def _text_condition(condition: dict[str, Any], value: Any) -> bool:
    kind = condition.get("type", "contains")
    if kind == "blank":
        return _blank(value)
    if kind == "notBlank":
        return not _blank(value)
    needle = _text(condition.get("filter")).casefold()
    hay = _text(value).casefold()
    if kind == "contains":
        return needle in hay
    if kind == "notContains":
        return needle not in hay
    if kind == "equals":
        return hay == needle
    if kind == "notEqual":
        return hay != needle
    if kind == "startsWith":
        return hay.startswith(needle)
    if kind == "endsWith":
        return hay.endswith(needle)
    return True  # an operator this version does not know filters nothing out


def _ordered_condition(kind: str, value: Any, low: Any, high: Any) -> bool:
    """Comparison operators shared by number and date filters."""
    if kind == "blank":
        return value is None
    if kind == "notBlank":
        return value is not None
    if value is None or low is None:
        # A blank cell matches no comparison; "not equal" keeps it, as the grid.
        return kind == "notEqual" and low is not None
    if kind == "equals":
        return value == low
    if kind == "notEqual":
        return value != low
    if kind == "greaterThan":
        return value > low
    if kind == "greaterThanOrEqual":
        return value >= low
    if kind == "lessThan":
        return value < low
    if kind == "lessThanOrEqual":
        return value <= low
    if kind == "inRange":
        return high is not None and low <= value <= high
    return True


def _condition(condition: dict[str, Any], value: Any) -> bool:
    filter_type = condition.get("filterType", "text")
    kind = condition.get("type", "contains")
    if filter_type == "number":
        return _ordered_condition(
            kind,
            to_number(value),
            to_number(condition.get("filter")),
            to_number(condition.get("filterTo")),
        )
    if filter_type == "date":
        cell = _as_date(value)
        low, high = (
            _as_date(condition.get("dateFrom")),
            _as_date(condition.get("dateTo")),
        )
        if cell is not None and low is not None and low.time() == time():
            cell = datetime(cell.year, cell.month, cell.day)  # the grid compares days
        return _ordered_condition(kind, cell, low, high)
    if filter_type == "set":
        allowed = {_text(v) for v in condition.get("values") or []}
        return _text(value) in allowed
    return _text_condition(condition, value)


def matches_column_filter(model: dict[str, Any], value: Any) -> bool:
    """Evaluate one column's AG Grid filter model against a cell value."""
    conditions = model.get("conditions")
    if conditions is None and "condition1" in model:  # format of older grid versions
        conditions = [model["condition1"], model.get("condition2") or {}]
    if conditions:
        results = [_condition(c, value) for c in conditions if c]
        return any(results) if model.get("operator") == "OR" else all(results)
    return _condition(model, value)


def matches_search(
    row: dict[str, Any], words: list[str], fields: tuple[str, ...]
) -> bool:
    """Quick-filter rule of the grid: every word occurs in some cell of the row."""
    if not words:
        return True
    cells = [_text(row.get(name)).casefold() for name in fields]
    return all(any(word in cell for cell in cells) for word in words)


# -- sort ---------------------------------------------------------------------


def _sort_value(value: Any) -> tuple[int, Any]:
    """A total order over mixed cells: blanks first, numbers, dates, then text."""
    if value is None or value == "":
        return (0, 0)
    number = to_number(value) if not isinstance(value, str) else None
    if number is not None:
        return (1, number)
    if isinstance(value, bool):
        return (1, int(value))
    if isinstance(value, (datetime, date, time)):
        return (2, value.isoformat())
    return (3, str(value).casefold())


def sort_rows(
    rows: list[dict[str, Any]], sort: tuple[dict[str, Any], ...]
) -> list[dict[str, Any]]:
    """Apply a multi-column sort model; the sort is stable, like the grid's."""
    ordered = list(rows)
    for rule in reversed([r for r in sort if r.get("sort") in ("asc", "desc")]):
        name = rule.get("colId")
        ordered.sort(
            key=lambda row, name=name: _sort_value(row.get(name)),
            reverse=rule["sort"] == "desc",
        )
    return ordered


# -- the pipeline --------------------------------------------------------------


def overlay(
    rows: list[dict[str, Any]], key_fields: list[str], draft: Draft
) -> tuple[list[dict[str, Any]], list[str | None]]:
    """Lay unsaved changes over committed rows; return rows and their keys."""
    result: list[dict[str, Any]] = []
    keys: list[str | None] = []
    for row in rows:
        key = row_key(row, key_fields)
        if key is not None and key in draft.deleted:
            continue
        if key is not None and key in draft.updated:
            row = {**row, **draft.updated[key]}
        result.append(row)
        keys.append(key)
    for number, row in enumerate(draft.inserted):
        result.append(dict(row))
        # A new row has no database key yet; it gets one of its own for this
        # revision so it can be selected, but it cannot carry a durable pin.
        keys.append(row_key(row, key_fields) or f"{NEW_ROW}{number}")
    return result, keys


def build_revision(
    committed: list[dict[str, Any]],
    source_fields: list[str],
    *,
    key_fields: list[str],
    generation: int = 0,
    draft: Draft | None = None,
    formulas: list[FormulaField] | None = None,
    view: ViewState | None = None,
    truncated: bool = False,
    units: dict[str, str] | None = None,
    row_formulas: Callable[[dict[str, Any]], None] | None = None,
) -> Revision:
    """Run the pipeline described in the module docstring and return its result.

    ``row_formulas`` is an optional hook that fills fields the editor computes
    itself (a sheet's own formula columns) before the analysis formulas run.
    """
    draft = draft or Draft()
    view = view or ViewState()
    formulas = formulas or []
    rows, keys = overlay(committed, key_fields, draft)
    if row_formulas is not None:
        rows = [dict(row) for row in rows]
        for row in rows:
            row_formulas(row)
    computed: Computed = compute(rows, formulas, source_fields)
    fields = (
        *source_fields,
        *(f.name for f in formulas if f.name not in source_fields),
    )
    total = len(computed.rows)

    words = [w for w in view.search.casefold().split() if w]
    active = {name: model for name, model in view.column_filters.items() if model}
    indexed = [
        (index, row)
        for index, row in enumerate(computed.rows)
        if matches_search(row, words, fields)
        and all(
            matches_column_filter(model, row.get(name))
            for name, model in active.items()
        )
    ]
    # Sort while each row still knows its original index (for keys and errors).
    position = {id(row): index for index, row in indexed}
    ordered = sort_rows([row for _index, row in indexed], view.sort)
    matching = [(position[id(row)], row) for row in ordered]

    if view.scope == "page" and view.page_keys is not None:
        chosen = [(i, r) for i, r in matching if keys[i] in view.page_keys]
    elif view.scope == "selected":
        chosen = [(i, r) for i, r in matching if keys[i] in view.selected_keys]
    else:
        chosen = matching

    final_keys = tuple(keys[i] for i, _row in chosen)
    remap = {old: new for new, (old, _row) in enumerate(chosen)}
    invalid = {
        name: {remap[i]: reason for i, reason in by_row.items() if i in remap}
        for name, by_row in computed.invalid.items()
    }
    # Keys that exist in the database: not missing and not a draft placeholder.
    all_keys = [k for k in keys if k is not None and not k.startswith(NEW_ROW)]
    return Revision(
        generation=generation,
        fields=tuple(fields),
        rows=tuple(row for _i, row in chosen),
        keys=final_keys,
        scope=view.scope,
        matching_count=len(matching),
        total_count=total,
        preview=bool(draft),
        truncated=truncated,
        units=dict(units or {}) | {f.name: f.unit for f in formulas if f.unit},
        invalid={name: by_row for name, by_row in invalid.items() if by_row},
        broken=dict(computed.broken),
        stable_keys=bool(key_fields)
        and len(all_keys) == len(keys)
        and len(set(all_keys)) == len(all_keys),
    )
