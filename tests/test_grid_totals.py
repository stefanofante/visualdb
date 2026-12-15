"""Sheet grid bookkeeping never replaces a table column, and totals,
subtotals and chart aggregates are exact for integers and decimals.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import Column, MetaData, String, Table

from dbvisual.app.numeric import aggregate, to_number
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import aggregate_summary, column_totals
from dbvisual.app.sheet_service import (
    SheetColumn,
    SheetView,
    build_operations,
    build_view,
)

# -- A02: grid bookkeeping never replaces a column ----------------------------


def _headless_grid(monkeypatch, view, rows, **options):
    from unittest.mock import Mock, MagicMock

    from dbvisual.app.components.grid import SheetGrid

    def fake_build(self):
        self.grid, self._search = MagicMock(options={}), Mock(value="")

    monkeypatch.setattr(SheetGrid, "_build", fake_build)
    return SheetGrid(view, rows, **options)


def test_grid_keeps_columns_named_like_its_bookkeeping_keys(monkeypatch) -> None:
    table = Table(
        "accounts",
        MetaData(),
        Column("__id__", String, primary_key=True),
        Column("__err__", String),
        Column("__newRow", String),
    )
    view = SheetView(
        main_table="accounts",
        columns=[
            SheetColumn("__id__", "__id__", "accounts", "__id__", False),
            SheetColumn("__err__", "__err__", "accounts", "__err__", True),
            SheetColumn("__newRow", "__newRow", "accounts", "__newRow", True),
        ],
        pk_fields=["__id__"],
    )
    row = {"__id__": "ACCOUNT-42", "__err__": "keep", "__newRow": "me"}
    grid = _headless_grid(monkeypatch, view, [row])

    shown = grid.rows[0]
    assert (shown["__id__"], shown["__err__"], shown["__newRow"]) == (
        "ACCOUNT-42",
        "keep",
        "me",
    )
    assert {grid._ID, grid._ERR, grid._NEW}.isdisjoint(view.field_to_column)

    # Edit, then delete: both operations address the real primary key.
    grid._on_cell_changed(
        type("E", (), {"args": {"data": {**shown, "__err__": "x"}, "colId": "__err__"}})
    )
    inserts, updates, deletes, originals = grid.collect_changes_with_originals()
    ops = build_operations(
        view,
        table,
        inserts=inserts,
        updates=updates,
        deletes=deletes,
        update_originals=originals,
    )
    assert [(op.kind, op.pk_values) for op in ops] == [
        ("update", {"__id__": "ACCOUNT-42"})
    ]
    assert ops[0].values["__err__"] == "x" and ops[0].expected["__err__"] == "keep"


def test_grid_original_snapshot_is_taken_before_formulas(monkeypatch, metadata) -> None:
    spec = build_queryspec(metadata, "orders", ["amount"], [])
    view = build_view(spec, metadata)
    grid = _headless_grid(
        monkeypatch,
        view,
        [{"id": 10, "amount": Decimal("100.00")}],
        formulas={"amount": "amount * 2", "double": "amount * 2"},
        totals={"double": "sum"},
    )
    row = grid.rows[0]
    assert row["amount"] == 200.0  # displayed value is computed
    # The optimistic-locking copy still holds what the database returned.
    assert grid._orig_by_id[row[grid._ID]]["amount"] == Decimal("100.00")
    assert "double" in grid._visible_fields()  # extra computed column is shown


# -- A04: totals keep cents ---------------------------------------------------

_BIG = [Decimal("1000000000000000.01"), Decimal("-1000000000000000.00")]


def test_totals_do_not_cancel_cents_on_large_amounts(monkeypatch, metadata) -> None:
    rows = [{"k": "a", "v": _BIG[0]}, {"k": "a", "v": _BIG[1]}, {"k": "a", "v": None}]
    assert column_totals(rows, {"v": "sum"})["v"] == Decimal("0.01")
    summary = aggregate_summary(rows, category="k", value="v", agg="sum")
    assert summary["series"][0]["data"] == [Decimal("0.01")]

    spec = build_queryspec(metadata, "orders", ["amount"], [])
    grid = _headless_grid(
        monkeypatch,
        build_view(spec, metadata),
        [{"id": 1, "amount": _BIG[0]}, {"id": 2, "amount": _BIG[1]}],
        totals={"amount": "sum"},
    )
    grid._recompute_totals()
    assert grid.grid.options["pinnedBottomRowData"][0]["amount"] == Decimal("0.01")


def test_numeric_helpers_reject_non_numbers_and_stay_exact() -> None:
    assert to_number(True) is None and to_number("abc") is None
    assert to_number(float("nan")) is None and to_number("Infinity") is None
    assert to_number(0.1) + to_number(0.2) == Decimal("0.3")
    assert aggregate([1, 2], "sum") == 3 and isinstance(aggregate([1, 2], "sum"), int)
    assert aggregate([Decimal("1.10"), 2], "avg") == Decimal("1.55")
    assert aggregate([], "sum") == 0 and aggregate([5, 5], "count") == 2
    # Mixed integer / decimal / text-number columns add up without a TypeError.
    mixed = [{"v": 1}, {"v": Decimal("2.5")}, {"v": "3"}, {"v": "n/a"}]
    assert column_totals(mixed, {"v": "sum"})["v"] == Decimal("6.5")
    assert column_totals(mixed, {"v": "count"})["v"] == 4
