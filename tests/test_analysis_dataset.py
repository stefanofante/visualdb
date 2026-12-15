"""The shared analysis result: draft overlay, filters, sort and scopes (LA-02, LA-03).

The acceptance case of the plan is reproduced here: 120 rows shown in three
pages of 50, a search, a column filter and the three scopes. Every consumer
(statistics, chart, exports) reads the same :class:`Revision`.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

import pytest

from dbvisual.app.analysis.dataset import (
    Draft,
    ViewState,
    build_revision,
    matches_column_filter,
    row_key,
    sort_rows,
)
from dbvisual.app.analysis.model import FormulaField

FIELDS = ["id", "customer", "region", "amount", "placed"]
REGIONS = ["North", "South", "East", "West"]


def _orders(count: int = 120) -> list[dict]:
    return [
        {
            "id": i,
            "customer": f"Customer {i % 7}",
            "region": REGIONS[i % 4],
            "amount": Decimal(i) * Decimal("1.50"),
            "placed": date(2026, 1 + i % 12, 1 + i % 28),
        }
        for i in range(1, count + 1)
    ]


def _page_keys(rows: list[dict], page: int, size: int = 50) -> frozenset[str]:
    return frozenset(f"[{r['id']}]" for r in rows[page * size : (page + 1) * size])


def _ids(revision) -> list[int]:
    return [row["id"] for row in revision.rows]


def _build(rows, **options):
    return build_revision(rows, FIELDS, key_fields=["id"], **options)


# -- keys ---------------------------------------------------------------------


def test_keys_keep_types_and_composite_parts_apart() -> None:
    assert row_key({"id": 7}, ["id"]) == "[7]"
    assert row_key({"id": "7"}, ["id"]) == '["7"]'  # text 7 is another key
    assert row_key({"a": "A_B", "b": "C"}, ["a", "b"]) != row_key(
        {"a": "A", "b": "B_C"}, ["a", "b"]
    )
    assert row_key({"d": date(2026, 3, 1), "n": Decimal("1.50")}, ["d", "n"]) == (
        '["2026-03-01","1.50"]'
    )
    assert row_key({"id": None}, ["id"]) is None  # incomplete key
    assert row_key({"id": 1}, []) is None  # keyless result


# -- the plan's filter-scope case ----------------------------------------------


def test_scopes_over_120_rows_in_three_pages() -> None:
    rows = _orders()
    filters = {"amount": {"filterType": "number", "type": "greaterThan", "filter": 60}}
    expected = [r["id"] for r in rows if r["region"] == "South" and r["amount"] > 60]
    assert len(expected) == 20  # ids 41, 45 ... 117

    everything = _build(rows, view=ViewState(search="south", column_filters=filters))
    assert _ids(everything) == expected
    assert (everything.count, everything.matching_count, everything.total_count) == (
        20,
        20,
        120,
    )
    assert everything.describe() == "All filtered rows · 20 rows"

    # Current page: the filtered rows that sit on the displayed page (51-100).
    page = _build(
        rows,
        view=ViewState(
            search="south",
            column_filters=filters,
            page_keys=_page_keys(rows, 1),
            scope="page",
        ),
    )
    assert _ids(page) == [i for i in expected if 51 <= i <= 100]
    assert page.matching_count == 20  # whole-result count is unaffected by paging
    assert page.describe() == "Current page · 12 rows of 20 matching"

    # Selected rows: the intersection of the selection with the matching rows.
    picked = frozenset({"[45]", "[49]", "[1]", "[2]"})  # 1 and 2 are filtered out
    selected = _build(
        rows,
        view=ViewState(
            search="south",
            column_filters=filters,
            selected_keys=picked,
            scope="selected",
        ),
    )
    assert _ids(selected) == [45, 49]
    assert selected.describe() == "Selected rows · 2 rows of 20 matching"


def test_changing_page_never_changes_whole_result_totals() -> None:
    rows = _orders()
    totals = set()
    for page in range(3):
        revision = _build(rows, view=ViewState(page_keys=_page_keys(rows, page)))
        totals.add((revision.count, sum(r["amount"] for r in revision.rows)))
    assert totals == {(120, Decimal("10890.00"))}


# -- draft overlay -------------------------------------------------------------


def test_draft_edit_moves_a_row_across_a_filter_and_a_group() -> None:
    rows = _orders(8)
    filters = {"region": {"filterType": "text", "type": "equals", "filter": "North"}}
    view = ViewState(column_filters=filters)
    committed = _build(rows, view=view)
    assert _ids(committed) == [4, 8] and not committed.preview

    # Row 1 (South) is edited to North: it enters the filter before any save.
    draft = Draft(updated={"[1]": {"region": "North"}})
    preview = _build(rows, view=view, draft=draft, generation=1)
    assert _ids(preview) == [1, 4, 8] and preview.preview
    assert "Preview" in preview.describe()
    # Row 4 edited away leaves it; a deleted row and a new row are honoured too.
    draft = Draft(
        updated={"[4]": {"region": "East"}},
        deleted=frozenset({"[8]"}),
        inserted=({"id": None, "customer": "New", "region": "North", "amount": 5},),
    )
    preview = _build(rows, view=view, draft=draft, generation=2)
    assert [r["customer"] for r in preview.rows] == ["New"]
    assert preview.keys == ("new:0",)  # no database key yet
    assert not preview.stable_keys  # so no durable pin on it
    # Discarding the draft is the committed result again.
    assert _ids(_build(rows, view=view, generation=3)) == [4, 8]
    assert rows[0]["region"] == "South"  # committed rows are never modified


# -- calculated columns in the pipeline ----------------------------------------


def test_formulas_run_before_filters_and_sort() -> None:
    rows = _orders(6)
    formulas = [FormulaField(name="vat", expression="amount * 0.22", unit="EUR")]
    revision = _build(
        rows,
        formulas=formulas,
        view=ViewState(
            column_filters={
                "vat": {"filterType": "number", "type": "greaterThan", "filter": 1}
            },
            sort=({"colId": "vat", "sort": "desc"},),
        ),
    )
    assert _ids(revision) == [6, 5, 4]
    assert revision.fields[-1] == "vat" and revision.units == {"vat": "EUR"}
    assert revision.rows[0]["vat"] == pytest.approx(1.98)


def test_invalid_rows_follow_their_row_through_filter_and_sort() -> None:
    rows = [
        {"id": 1, "n": 4, "d": 2},
        {"id": 2, "n": 4, "d": 0},
        {"id": 3, "n": 9, "d": 3},
    ]
    revision = build_revision(
        rows,
        ["id", "n", "d"],
        key_fields=["id"],
        formulas=[FormulaField(name="q", expression="n / d")],
        view=ViewState(sort=({"colId": "id", "sort": "desc"},)),
    )
    assert [r["id"] for r in revision.rows] == [3, 2, 1]
    assert revision.invalid == {"q": {1: "Division by zero."}}  # index of id 2 now


# -- grid filter and sort models -----------------------------------------------


@pytest.mark.parametrize(
    ("model", "value", "expected"),
    [
        ({"filterType": "text", "type": "contains", "filter": "ANN"}, "Hannah", True),
        ({"filterType": "text", "type": "notContains", "filter": "x"}, None, True),
        ({"filterType": "text", "type": "startsWith", "filter": "ha"}, "Hannah", True),
        ({"filterType": "text", "type": "endsWith", "filter": "z"}, "Hannah", False),
        ({"filterType": "text", "type": "blank"}, "", True),
        ({"filterType": "text", "type": "notBlank"}, None, False),
        (
            {"filterType": "number", "type": "equals", "filter": 1.5},
            Decimal("1.50"),
            True,
        ),
        ({"filterType": "number", "type": "lessThan", "filter": 2}, None, False),
        ({"filterType": "number", "type": "notEqual", "filter": 2}, None, True),
        (
            {"filterType": "number", "type": "inRange", "filter": 1, "filterTo": 3},
            2,
            True,
        ),
        (
            {"filterType": "date", "type": "equals", "dateFrom": "2026-03-01 00:00:00"},
            datetime(2026, 3, 1, 14, 30),
            True,
        ),
        (
            {
                "filterType": "date",
                "type": "greaterThan",
                "dateFrom": "2026-03-01 00:00:00",
            },
            date(2026, 3, 2),
            True,
        ),
        (
            {
                "filterType": "number",
                "operator": "OR",
                "conditions": [
                    {"filterType": "number", "type": "lessThan", "filter": 0},
                    {"filterType": "number", "type": "greaterThan", "filter": 10},
                ],
            },
            11,
            True,
        ),
        (
            {
                "filterType": "text",
                "operator": "AND",
                "condition1": {"filterType": "text", "type": "contains", "filter": "a"},
                "condition2": {"filterType": "text", "type": "contains", "filter": "z"},
            },
            "abc",
            False,
        ),
    ],
)
def test_grid_filter_models(model, value, expected) -> None:
    assert matches_column_filter(model, value) is expected


def test_search_requires_every_word_like_the_grid_quick_filter() -> None:
    rows = _orders(12)
    hits = _build(rows, view=ViewState(search="  customer 3   WEST "))
    assert _ids(hits) == [3]  # "Customer 3" in the West region
    assert _build(rows, view=ViewState(search="nomatch")).count == 0


def test_multi_column_sort_is_stable_and_puts_blanks_first() -> None:
    rows = [
        {"id": 1, "g": "b", "v": 2},
        {"id": 2, "g": "a", "v": None},
        {"id": 3, "g": "b", "v": 1},
        {"id": 4, "g": "a", "v": 5},
    ]
    ordered = sort_rows(
        rows, ({"colId": "g", "sort": "asc"}, {"colId": "v", "sort": "asc"})
    )
    assert [r["id"] for r in ordered] == [2, 4, 3, 1]
    ordered = sort_rows(rows, ({"colId": "v", "sort": "desc"},))
    assert [r["id"] for r in ordered] == [4, 1, 3, 2]
    assert sort_rows(rows, ()) == rows


def test_keyless_result_is_analysed_without_stable_keys() -> None:
    rows = [{"region": "North", "total": 3}, {"region": "South", "total": 4}]
    revision = build_revision(rows, ["region", "total"], key_fields=[])
    assert revision.count == 2 and revision.keys == (None, None)
    assert not revision.stable_keys
    # A selection scope on a keyless result selects nothing rather than guessing.
    selected = build_revision(
        rows,
        ["region", "total"],
        key_fields=[],
        view=ViewState(scope="selected", selected_keys=frozenset({"[1]"})),
    )
    assert selected.count == 0
