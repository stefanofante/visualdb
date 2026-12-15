"""Grouping metadata cannot overwrite columns returned by a user's query."""

from openpyxl import load_workbook

from dbvisual.app.report_service import flatten_group_rows, group_with_subtotals
from dbvisual.app.snapshot_service import render_html, write_xlsx_snapshot


FIELDS = ["region", "_type", "_level", "_group", "_count", "_type_"]
ROW = dict(zip(FIELDS, ["North", "customer type", "customer level", "customer group", 42, "extra"]))


def test_group_metadata_preserves_every_detail_field():
    flat = flatten_group_rows(group_with_subtotals([ROW], ["region"], {}), FIELDS)
    detail = flat[1]
    assert {field: detail[field] for field in FIELDS} == ROW
    assert "detail" in [v for k, v in detail.items() if k not in FIELDS]
    assert 1 in [v for k, v in detail.items() if k not in FIELDS]


def test_grouped_snapshots_preserve_colliding_columns(tmp_path):
    document = render_html("Collision", FIELDS, [ROW], group_by=["region"])
    assert "customer group" in document
    assert "class='detail'" in document
    path = write_xlsx_snapshot("Collision", FIELDS, [ROW], group_by=["region"],
                               dir_override=tmp_path)
    workbook = load_workbook(path)
    assert [cell.value for cell in workbook.active[3]][1:-1] == list(ROW.values())
    workbook.close()
