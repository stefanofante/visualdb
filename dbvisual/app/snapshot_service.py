"""Point-in-time snapshots — self-contained HTML and Excel (.xlsx) exports.

A *snapshot* freezes a report's current rows (already filtered/grouped in the UI)
into a portable artifact that needs no database:

* HTML — a single file with inline styling and data (no external assets), so it
  opens anywhere and reflects exactly what was on screen, including group subtotals.
* Excel — an ``.xlsx`` workbook (via openpyxl) with the detail rows and, when a
  grouping is supplied, group header and subtotal rows.

A snapshot can carry ``details`` - label and text pairs that say what the rows
are (scope, filters, whether unsaved edits are included) - and extra ``sections``,
each a titled flat table (the statistics of an analysis). HTML shows them above
and below the main table; Excel puts them on sheets of their own.

Files are written under the user data directory in a ``snapshots`` folder.
"""

from __future__ import annotations

import html
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

Details = list[tuple[str, str]]
Sections = list[tuple[str, list[str], list[dict[str, Any]]]]

from dbvisual.app.app_settings import data_dir
from dbvisual.app.numeric import plain_number
from dbvisual.app.report_service import (
    TotalOperation,
    group_rows_with_total,
    group_row_keys,
    group_with_subtotals,
)

__all__ = [
    "render_html",
    "snapshot_dir",
    "write_html_snapshot",
    "write_xlsx_snapshot",
]


def snapshot_dir(dir_override: str | Path | None = None) -> Path:
    """Return (creating if needed) the snapshots folder under the data dir."""
    path = data_dir(dir_override) / "snapshots"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid4().hex


def _safe_name(name: str) -> str:
    keep = "-_. "
    cleaned = "".join(c for c in name if c.isalnum() or c in keep).strip()
    return cleaned.replace(" ", "_") or "snapshot"


# -- HTML -------------------------------------------------------------------

_HTML_STYLE = """
body { font-family: system-ui, Arial, sans-serif; margin: 24px; color: #1f2937; }
h1 { font-size: 20px; margin: 0 0 4px; }
.meta { color: #6b7280; font-size: 12px; margin-bottom: 16px; }
table { border-collapse: collapse; width: 100%; font-size: 13px; }
th, td { border: 1px solid #e5e7eb; padding: 6px 8px; text-align: left; }
th { background: #f3f4f6; }
tr.group td { background: #eef2ff; font-weight: 700; }
tr.subtotal td { background: #eef2f7; font-weight: 700; }
table.about { width: auto; margin-bottom: 16px; }
table.about th { background: none; border: 0; padding: 2px 16px 2px 0; }
table.about td { border: 0; padding: 2px 0; }
h2 { font-size: 16px; margin: 24px 0 8px; }
""".strip()


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, Decimal):
        value = format(value, "f")  # never scientific notation for an amount
    return html.escape(str(value))


def render_html(
    title: str,
    fields: list[str],
    rows: list[dict[str, Any]],
    *,
    group_by: list[str] | None = None,
    value_aggs: dict[str, TotalOperation] | None = None,
    sort_by: str = "caption",
    descending: bool = False,
    details: Details | None = None,
    sections: Sections | None = None,
) -> str:
    """Render a self-contained HTML document for ``rows``.

    When ``group_by`` is given, the table is rendered as group header / detail /
    subtotal rows; otherwise a flat table of ``fields`` is produced.
    """
    generated = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    head = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title>"
        f"<style>{_HTML_STYLE}</style></head><body>"
        f"<h1>{html.escape(title)}</h1>"
        f"<div class='meta'>Snapshot generated {generated} - {len(rows)} rows</div>"
    )
    if details:
        lines = "".join(
            f"<tr><th>{html.escape(label)}</th><td>{html.escape(text)}</td></tr>"
            for label, text in details
        )
        head += f"<table class='about'><tbody>{lines}</tbody></table>"
    if group_by:
        body = _html_grouped(
            fields, rows, group_by, value_aggs or {}, sort_by, descending
        )
    else:
        body = _html_flat(fields, rows)
    for heading, section_fields, section_rows in sections or []:
        body += f"<h2>{html.escape(heading)}</h2>"
        body += _html_flat(section_fields, section_rows).replace(
            "<table>", "<table class='section'>", 1
        )
    return head + body + "</body></html>"


def _html_flat(fields: list[str], rows: list[dict[str, Any]]) -> str:
    header = "".join(f"<th>{html.escape(f)}</th>" for f in fields)
    body = []
    for r in rows:
        cells = "".join(f"<td>{_cell(r.get(f))}</td>" for f in fields)
        body.append(f"<tr>{cells}</tr>")
    return (
        f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    )


def _html_grouped(
    fields: list[str],
    rows: list[dict[str, Any]],
    group_by: list[str],
    value_aggs: dict[str, TotalOperation],
    sort_by: str,
    descending: bool,
) -> str:
    tree = group_with_subtotals(
        rows, group_by, value_aggs, sort_by=sort_by, descending=descending
    )
    flat = group_rows_with_total(tree, fields, rows, value_aggs)
    keys = group_row_keys(fields)
    cols = [keys["_group"], *fields, keys["_count"]]
    header = "".join(
        f"<th>{html.escape('Group' if c == keys['_group'] else 'Count' if c == keys['_count'] else c)}</th>"
        for c in cols
    )
    body = []
    for r in flat:
        kind = r.get(keys["_type"], "detail")
        indent = "\u2003" * int(r.get(keys["_level"], 0))
        cells = []
        for c in cols:
            if c == keys["_group"]:
                val = indent + str(r.get(c, "")) if c in r else ""
                cells.append(f"<td>{html.escape(val)}</td>")
            else:
                cells.append(f"<td>{_cell(r.get(c))}</td>")
        body.append(
            f"<tr class='{html.escape(str(kind), quote=True)}'>{''.join(cells)}</tr>"
        )
    return (
        f"<table><thead><tr>{header}</tr></thead><tbody>{''.join(body)}</tbody></table>"
    )


def write_html_snapshot(
    title: str,
    fields: list[str],
    rows: list[dict[str, Any]],
    *,
    group_by: list[str] | None = None,
    value_aggs: dict[str, TotalOperation] | None = None,
    sort_by: str = "caption",
    descending: bool = False,
    details: Details | None = None,
    sections: Sections | None = None,
    dir_override: str | Path | None = None,
) -> Path:
    """Write an HTML snapshot and return its path."""
    doc = render_html(
        title,
        fields,
        rows,
        group_by=group_by,
        value_aggs=value_aggs,
        sort_by=sort_by,
        descending=descending,
        details=details,
        sections=sections,
    )
    path = snapshot_dir(dir_override) / f"{_safe_name(title)}-{_timestamp()}.html"
    path.write_text(doc, encoding="utf-8")
    return path


# -- Excel ------------------------------------------------------------------


def write_xlsx_snapshot(
    title: str,
    fields: list[str],
    rows: list[dict[str, Any]],
    *,
    group_by: list[str] | None = None,
    value_aggs: dict[str, TotalOperation] | None = None,
    sort_by: str = "caption",
    descending: bool = False,
    details: Details | None = None,
    sections: Sections | None = None,
    dir_override: str | Path | None = None,
) -> Path:
    """Write an ``.xlsx`` snapshot and return its path.

    Without grouping, a single header row + detail rows are written. With grouping,
    group header rows and subtotal rows are interleaved with the detail rows.
    The first sheet always holds the rows; ``sections`` and ``details`` follow
    on sheets named after them and ``About``.
    """
    from openpyxl import Workbook
    from openpyxl.cell import Cell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font, PatternFill
    from openpyxl.workbook.child import INVALID_TITLE_REGEX

    wb = Workbook()
    ws = wb.active
    ws.title = "Snapshot"

    def append(values, ws=None):
        ws = ws or wb.active
        cells = []
        for value in values:
            # Excel stores numbers as 64-bit floats. A NUMERIC(38, 2) amount or
            # a 20-digit integer is written as text so every digit survives.
            value = plain_number(value)
            if isinstance(value, (datetime, time)) and value.tzinfo is not None:
                value = value.isoformat()
            elif isinstance(value, (bytes, bytearray, memoryview)):
                value = str(bytes(value))
            elif value is not None and not isinstance(
                value, (str, bool, int, float, Decimal, date, time, timedelta)
            ):
                value = str(value)
            if isinstance(value, str):
                value = ILLEGAL_CHARACTERS_RE.sub("", value)
            cell = Cell(ws, value=value)
            if isinstance(value, str):
                # Explicit string type: never evaluated as a formula.
                cell.data_type = "s"
            cells.append(cell)
        ws.append(cells)

    bold = Font(bold=True)
    group_fill = PatternFill("solid", fgColor="EEF2FF")
    subtotal_fill = PatternFill("solid", fgColor="EEF2F7")

    if group_by:
        header = ["Group", *fields, "Count"]
        append(header)
        for c in ws[1]:
            c.font = bold
        tree = group_with_subtotals(
            rows, group_by, value_aggs or {}, sort_by=sort_by, descending=descending
        )
        keys = group_row_keys(fields)
        for r in group_rows_with_total(tree, fields, rows, value_aggs):
            kind = r.get(keys["_type"], "detail")
            indent = "    " * int(r.get(keys["_level"], 0))
            group_txt = (indent + str(r.get(keys["_group"], ""))) if keys["_group"] in r else ""
            row_values = [group_txt]
            for f in fields:
                row_values.append(r.get(f))
            row_values.append(r.get(keys["_count"]))
            append(row_values)
            if kind in ("group", "subtotal"):
                fill = group_fill if kind == "group" else subtotal_fill
                for c in ws[ws.max_row]:
                    c.font = bold
                    c.fill = fill
    else:
        append(fields)
        for c in ws[1]:
            c.font = bold
        for r in rows:
            append([r.get(f) for f in fields])

    for heading, section_fields, section_rows in sections or []:
        sheet_title = INVALID_TITLE_REGEX.sub("_", ILLEGAL_CHARACTERS_RE.sub("", heading))
        sheet = wb.create_sheet(sheet_title[:31] or "Section")
        append(section_fields, sheet)
        for c in sheet[1]:
            c.font = bold
        for r in section_rows:
            append([r.get(f) for f in section_fields], sheet)
    if details:
        about = wb.create_sheet("About")
        for label, text in details:
            append([label, text], about)
        for c in about["A"]:
            c.font = bold

    path = snapshot_dir(dir_override) / f"{_safe_name(title)}-{_timestamp()}.xlsx"
    wb.save(path)
    return path
