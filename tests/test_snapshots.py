"""Tests for point-in-time snapshots (self-contained HTML and Excel)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from datetime import datetime, time, timezone, timedelta
from uuid import UUID

import pytest

from openpyxl import load_workbook

from dbvisual.app.snapshot_service import (
    render_html,
    snapshot_dir,
    write_html_snapshot,
    write_xlsx_snapshot,
)

FIELDS = ["region", "city", "amount"]


def _rows() -> list[dict[str, Any]]:
    return [
        {"region": "North", "city": "Rome", "amount": 100},
        {"region": "North", "city": "Milan", "amount": 40},
        {"region": "South", "city": "Bari", "amount": 200},
    ]


def test_snapshot_dir_created(tmp_path: Path) -> None:
    d = snapshot_dir(tmp_path)
    assert d.exists() and d.is_dir()
    assert d.name == "snapshots"


def test_render_html_flat_contains_data() -> None:
    doc = render_html("Sales", FIELDS, _rows())
    assert "<html" in doc and "</html>" in doc
    assert "Rome" in doc and "Bari" in doc
    assert "200" in doc
    # self-contained: inline style, no external asset references
    assert "<style>" in doc
    assert "http://" not in doc and "https://" not in doc


def test_render_html_grouped_has_subtotals() -> None:
    doc = render_html(
        "Sales",
        FIELDS,
        _rows(),
        group_by=["region"],
        value_aggs={"amount": "sum"},
    )
    assert "class='group'" in doc
    assert "class='subtotal'" in doc
    # North subtotal = 140, South subtotal = 200
    assert "140" in doc and "200" in doc and ">340<" in doc


def test_write_html_snapshot_roundtrip(tmp_path: Path) -> None:
    path = write_html_snapshot("My Report", FIELDS, _rows(), dir_override=tmp_path)
    assert path.exists()
    assert path.suffix == ".html"
    text = path.read_text(encoding="utf-8")
    assert "Milan" in text
    assert "My Report" in text


def test_write_xlsx_flat_rows(tmp_path: Path) -> None:
    path = write_xlsx_snapshot("Flat", FIELDS, _rows(), dir_override=tmp_path)
    assert path.exists() and path.suffix == ".xlsx"
    wb = load_workbook(path)
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert header == FIELDS
    # header + 3 detail rows
    assert ws.max_row == 4
    values = [tuple(c.value for c in row) for row in ws.iter_rows(min_row=2)]
    assert ("North", "Rome", 100) in values


def test_write_xlsx_grouped_has_subtotals(tmp_path: Path) -> None:
    path = write_xlsx_snapshot(
        "Grouped",
        FIELDS,
        _rows(),
        group_by=["region"],
        value_aggs={"amount": "sum"},
        dir_override=tmp_path,
    )
    wb = load_workbook(path)
    ws = wb.active
    header = [c.value for c in ws[1]]
    assert header == ["Group", *FIELDS, "Count"]
    # collect the amount column across all rows and look for the 140 subtotal
    amounts = {row[3].value for row in ws.iter_rows(min_row=2)}
    assert 140.0 in amounts  # North subtotal
    assert 200.0 in amounts  # South subtotal
    assert [c.value for c in ws[ws.max_row]][-2:] == [340, 3]
    # a group header row carries the group caption in the first column
    groups = [row[0].value for row in ws.iter_rows(min_row=2)]
    assert any(g and "region: North" in g for g in groups)


@pytest.mark.parametrize("value,expected", [
    (datetime(2026, 12, 2, 10, tzinfo=timezone(timedelta(hours=2))),
     "2026-12-02T10:00:00+02:00"),
    (time(10, 30, tzinfo=timezone.utc), "10:30:00+00:00"),
    (UUID(int=1), "00000000-0000-0000-0000-000000000001"),
    ({"a": 1}, "{'a': 1}"),
    ([1, 2], "[1, 2]"),
    (b"\x00\x01", "b'\\x00\\x01'"),
    ("before\x00\x01after", "beforeafter"),
])
def test_xlsx_represents_server_values_as_safe_text(tmp_path, value, expected):
    path = write_xlsx_snapshot("Types", ["value"], [{"value": value}],
                               dir_override=tmp_path)
    workbook = load_workbook(path)
    assert workbook.active["A2"].value == expected
    assert workbook.active["A2"].data_type == "s"
    workbook.close()


def test_xlsx_sanitizes_section_titles(tmp_path):
    path = write_xlsx_snapshot("Titles", [], [],
                               sections=[("Sales/purchases: [2026]", ["x"], [{"x": 1}])],
                               dir_override=tmp_path)
    workbook = load_workbook(path)
    assert workbook.sheetnames == ["Snapshot", "Sales_purchases_ _2026_"]
    assert workbook.worksheets[1]["A2"].value == 1
    workbook.close()


def test_grouped_margin_ratio_matches_sql_grid_csv_html_excel(tmp_path):
    import csv
    import io
    import sqlite3
    from decimal import Decimal
    from dbvisual.app.exports import spreadsheet_csv
    from dbvisual.app.report_service import (
        RatioOfSums, column_totals, group_rows_with_total, group_with_subtotals
    )

    fields = ["area", "product", "margin", "revenue", "pct"]
    with sqlite3.connect(":memory:") as con:
        con.execute("CREATE TABLE sales(area TEXT, product TEXT, margin INT, revenue INT)")
        con.executemany("INSERT INTO sales VALUES(?,?,?,?)", [
            ("N", "A", 10, 20), ("N", "B", 20, 180), ("S", "A", 30, 100),
            ("Z", "C", 0, 0), ("ignore", "A", 40, 100)
        ])
        con.row_factory = sqlite3.Row
        rows = [dict(r) for r in con.execute(
            "SELECT *, 100.0*margin/revenue AS pct FROM sales WHERE area!='ignore'"
        )]
        target, wrong = con.execute(
            "SELECT 100.0*sum(margin)/sum(revenue), avg(100.0*margin/revenue) "
            "FROM sales WHERE area!='ignore'"
        ).fetchone()
    assert target == 20 and target != wrong
    agg = {"pct": RatioOfSums("margin", "revenue")}
    options = dict(group_by=["area", "product"], value_aggs=agg, sort_by="total", descending=True)
    tree = group_with_subtotals(rows, **options)
    assert [n.subtotals["pct"] for n in tree] == [30, 15, None]
    flat = group_rows_with_total(tree, fields, rows, agg)
    assert flat[-1]["pct"] == target
    assert flat[-1]["_count"] == len(rows)
    exported = spreadsheet_csv(fields, fields, flat)
    assert Decimal(list(csv.reader(io.StringIO(exported)))[-1][-1]) == target
    html = render_html("Margin", fields, rows, **options)
    assert ">20</td><td>4</td>" in html
    path = write_xlsx_snapshot("Margin", fields, rows, dir_override=tmp_path, **options)
    book = load_workbook(path)
    try:
        assert book.active.cell(book.active.max_row, len(fields)+1).value == target
    finally:
        book.close()
    assert column_totals([], agg)["pct"] is None
    assert column_totals([dict(margin=0, revenue=1)], agg)["pct"] == 0
    assert column_totals([dict(margin=None, revenue=1)], agg)["pct"] is None
    big = Decimal("123456789012345678901234567890.01")
    assert column_totals([dict(margin=big, revenue=100)], agg)["pct"] == big
