"""Amounts wider than a float or than Python's default decimal precision.

``NUMERIC(38, 2)`` holds 36 integer digits. With ``x = 10**27`` the two values
``x.01`` and ``-x.00`` differ by one cent; a total that reports anything but
``0.01`` has lost money. The path under test goes from a DuckDB ``DECIMAL(38,2)``
column through report totals, grouped subtotals, the sheet's totals row and the
HTML and Excel snapshots, reopening the files that were written.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from dbvisual.app.analysis.charts import build_plot
from dbvisual.app.analysis.dataset import build_revision
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.analysis.stats import summarize_revision
from dbvisual.app.numeric import (
    aggregate,
    exact_sum,
    plain_number,
    rounded,
    to_number,
)
from dbvisual.app.pages.reports import _display_row
from dbvisual.app.report_service import (
    ReportSpec,
    aggregate_summary,
    column_totals,
    flatten_group_rows,
    group_with_subtotals,
    load_report_rows,
)
from dbvisual.app.snapshot_service import render_html, write_xlsx_snapshot
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.introspect import reflect_schema

X = 10**27
BIG = Decimal(f"{X}.01")
NEG = Decimal(f"-{X}.00")
CENT = Decimal("0.01")


def test_sum_of_wide_decimals_keeps_the_cent() -> None:
    assert sum([BIG, NEG]) != CENT  # what the default context does: the defect
    assert exact_sum([BIG, NEG]) == CENT
    assert aggregate([BIG, NEG], "sum") == CENT
    assert aggregate([NEG, BIG, 5], "sum") == Decimal("5.01")
    assert aggregate([BIG], "sum") == BIG  # a single value is not rounded either
    assert aggregate([BIG, BIG], "avg") == BIG
    assert aggregate([BIG, NEG], "min") == NEG and aggregate([BIG, NEG], "max") == BIG
    assert to_number(f"{X}.01") == BIG  # text keeps every digit too
    assert rounded(BIG, 1) == Decimal(f"{X}.0")
    assert exact_sum([2**70, 1]) == 2**70 + 1  # integers stay integers


def test_plain_number_keeps_digits_a_float_would_lose() -> None:
    assert plain_number(BIG) == f"{X}.01"
    assert plain_number(2**63) == str(2**63)
    assert plain_number(Decimal("1E+30")) == "1" + "0" * 30
    assert plain_number(NEG) == f"-{X}.00"  # large even without a fraction
    assert plain_number(Decimal("0.1234567890123456")) == "0.1234567890123456"
    # Values a float shows faithfully stay numbers.
    for value in (
        Decimal("10.50"),
        Decimal("0.01"),
        Decimal("999999999999.99"),
        Decimal("0"),
        42,
        2**53,
        Decimal("-3"),
    ):
        assert plain_number(value) is value
    for other in (None, True, "text", 1.5):
        assert plain_number(other) is other


@pytest.fixture
def ledger(tmp_path):
    engine = build_engine(
        ConnectionConfig(dialect="duckdb", database=str(tmp_path / "ledger.duckdb"))
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE ledger (id INTEGER PRIMARY KEY, account VARCHAR, "
                "amount DECIMAL(38,2))"
            )
        )
        conn.execute(
            text(
                f"INSERT INTO ledger VALUES (1, 'A', {X}.01), (2, 'A', -{X}.00), "
                f"(3, 'B', 10.50), (4, 'B', NULL)"
            )
        )
    yield engine
    engine.dispose()


def _rows(engine):
    report = ReportSpec(
        connection_id=1,
        source="custom",
        custom_sql="SELECT id, account, amount FROM ledger ORDER BY id",
    )
    return load_report_rows(engine, reflect_schema(engine), report)


def test_report_totals_and_subtotals_on_numeric_38_2(ledger) -> None:
    fields, rows = _rows(ledger)
    assert rows[0]["amount"] == BIG  # the driver returned every digit

    assert column_totals(rows, {"amount": "sum"})["amount"] == Decimal("10.51")
    tree = group_with_subtotals(rows, ["account"], {"amount": "sum"})
    assert {n.caption: n.subtotals["amount"] for n in tree} == {
        "A": CENT,
        "B": Decimal("10.50"),
    }
    summary = aggregate_summary(rows, category="account", value="amount")
    assert summary["series"][0]["data"] == [CENT, Decimal("10.50")]
    # Floats appear only in the chart that is drawn.
    analysis = AnalysisSpec(
        chart=Chart(
            type="column",
            x=FieldRef.source("account"),
            series=[Series(y=FieldRef.source("amount"))],
        )
    )
    revision = build_revision(rows, fields, key_fields=["id"])
    plot = build_plot(revision, analysis)
    assert [d["value"] for d in plot.option["series"][0]["data"]] == [
        [0, pytest.approx(0.01)],
        [1, 10.5],
    ]
    # The statistics of the same revision keep the exact decimals.
    overall = summarize_revision(revision, ["amount"])[0].summaries[0]
    assert overall.sum == Decimal("10.51")

    # The grid shows the exact digits of the wide values and plain numbers else.
    shown = [_display_row(r) for r in flatten_group_rows(tree, fields)]
    amounts = [r.get("amount") for r in shown]
    assert f"{X}.01" in amounts and f"-{X}.00" in amounts
    assert CENT in amounts and Decimal("10.50") in amounts


def test_sheet_totals_row_on_wide_decimals(ledger, monkeypatch) -> None:
    from unittest.mock import MagicMock, Mock

    from dbvisual.app.components.grid import SheetGrid
    from dbvisual.app.query_builder import build_queryspec
    from dbvisual.app.sheet_service import build_view, load_rows

    monkeypatch.setattr(
        SheetGrid,
        "_build",
        lambda self: (
            setattr(self, "grid", MagicMock(options={}))
            or setattr(self, "_search", Mock(value=""))
        ),
    )
    metadata = reflect_schema(ledger)
    spec = build_queryspec(metadata, "ledger", ["account", "amount"], [])
    _fields, rows = load_rows(ledger, metadata, spec)
    grid = SheetGrid(build_view(spec, metadata), rows, totals={"amount": "sum"})
    grid._recompute_totals()
    assert grid.grid.options["pinnedBottomRowData"][0]["amount"] == Decimal("10.51")

    grid.totals = {"amount": "avg"}
    grid._recompute_totals()  # round() would raise InvalidOperation here
    assert grid.grid.options["pinnedBottomRowData"][0]["amount"] == Decimal("3.5033")


def test_snapshots_reopen_with_every_digit(ledger, tmp_path) -> None:
    fields, rows = _rows(ledger)
    options = dict(group_by=["account"], value_aggs={"amount": "sum"})

    path = write_xlsx_snapshot("Ledger", fields, rows, dir_override=tmp_path, **options)
    sheet = load_workbook(path).active
    cells = [[c.value for c in row] for row in sheet.iter_rows()]
    amount = cells[0].index("amount")
    by_group = {row[0].strip(): row[amount] for row in cells if row[0]}
    assert (
        by_group["Subtotal A"] == pytest.approx(0.01) and by_group["Subtotal B"] == 10.5
    )
    details = [row[amount] for row in cells[1:] if not row[0]]
    # Wide amounts are text with all digits; ordinary ones remain numbers.
    assert details == [f"{X}.01", f"-{X}.00", 10.5, None]

    flat = write_xlsx_snapshot("Flat", fields, rows, dir_override=tmp_path)
    values = [row[2].value for row in load_workbook(flat).active.iter_rows(min_row=2)]
    assert values == [f"{X}.01", f"-{X}.00", 10.5, None]

    html = render_html("Ledger", fields, rows, **options)
    assert f">{X}.01<" in html and ">0.01<" in html and "E+" not in html


def test_wide_decimals_are_written_and_guarded_exactly(ledger) -> None:
    from dbvisual.core.crud import ConflictError, insert_record, update_record

    table = reflect_schema(ledger).tables["ledger"]
    insert_record(ledger, table, {"id": 9, "account": "C", "amount": BIG})
    with ledger.connect() as conn:
        stored = conn.execute(text("SELECT amount FROM ledger WHERE id = 9")).scalar()
        loaded = conn.execute(table.select().where(table.c.id == 9)).mappings().one()
    assert stored == BIG and loaded["amount"] == BIG

    # The optimistic-locking guard matches the exact stored amount, and a value
    # that differs only in the cents is a conflict.
    assert (
        update_record(ledger, table, {"id": 9}, {"account": "D"}, {"amount": BIG}) == 1
    )
    with pytest.raises(ConflictError):
        update_record(
            ledger, table, {"id": 9}, {"account": "E"}, {"amount": Decimal(f"{X}.02")}
        )
