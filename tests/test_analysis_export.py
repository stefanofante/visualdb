"""Exports hold exactly the rows and values of the analysis on screen (LA-10).

Each case builds a live session on scripted rows, freezes it as the panel does
when the user chooses a format, writes the file and reads it back with an
independent reader (``csv``, ``openpyxl``, a regular expression over the HTML).
"""

from __future__ import annotations

import asyncio
import csv
import io
import re
import threading
from decimal import Decimal

import pytest
from nicegui import core
from openpyxl import load_workbook

from dbvisual.app.analysis import session as live
from dbvisual.app.analysis.dataset import Draft, ViewState
from dbvisual.app.analysis.export import (
    describe_filter,
    freeze,
    rows_csv,
    rows_tsv,
    write_html,
    write_xlsx,
)
from dbvisual.app.analysis.model import AnalysisSpec, FieldRef, FormulaField
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.core.rowstream import Rows
from tests.test_analysis_session import ScriptedSource
from tests.test_editor_release import _headless_grid

BIG = Decimal("1000000000000000000000000000.01")  # 30 significant digits


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def app_loop(monkeypatch):
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())
    yield
    live.end_all("The test ended.")


def _measurements() -> Rows:
    """Six rows: two rooms, one empty reading, one zero divisor, one risky text."""
    data = [
        (1, "Hall", "=cmd|' /C calc'!A0", Decimal("12.50"), 5),
        (2, "Hall", "north", Decimal("7.25"), 0),  # division by zero
        (3, "Lab", "south", None, 2),  # missing input
        (4, "Lab", "east", BIG, 4),
        (5, "Hall", "west", Decimal("-3.00"), 3),
        (6, "Lab", "roof", Decimal("9.75"), 1),
    ]
    fields = ["id", "room", "note", "amount", "parts"]
    return Rows(fields, [dict(zip(fields, row)) for row in data])


async def _session(view: ViewState | None = None) -> AnalysisSession:
    analysis = AnalysisSpec(
        name="Per part",
        formulas=[FormulaField(name="each", expression="amount / parts", unit="EUR")],
    )
    analysis.statistics.fields = [FieldRef.source("amount")]
    analysis.statistics.group_by = [FieldRef.source("room")]
    source = ScriptedSource(_measurements())
    source.title = "Readings"
    source.view = view or ViewState()
    session = AnalysisSession(source, analysis)
    await session.refresh()
    return session


def _csv(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def _xlsx(path) -> dict[str, list[list]]:
    book = load_workbook(path)
    return {s.title: [[c.value for c in row] for row in s.iter_rows()] for s in book}


def _html_rows(document: str) -> list[list[str]]:
    """Rows of the main table (the first table without a class)."""
    table = re.search(r"<table><thead>.*?</table>", document, re.S).group(0)
    body = table.split("<tbody>")[1]
    return [
        re.findall(r"<td>(.*?)</td>", row) for row in re.findall(r"<tr>.*?</tr>", body)
    ]


# -- the table is the displayed revision ----------------------------------------


@pytest.mark.anyio
async def test_every_format_holds_the_rows_of_the_revision_in_its_order(
    app_loop, tmp_path
) -> None:
    view = ViewState(
        column_filters={
            "parts": {"filterType": "number", "type": "greaterThan", "filter": 0}
        },
        sort=({"colId": "amount", "sort": "desc"},),
    )
    session = await _session(view)
    revision = session.snapshot.revision
    shown = [row["id"] for row in revision.rows]
    # Row 2 is filtered out; the empty amount sorts last when descending.
    assert shown == [4, 1, 6, 5, 3] and revision.count == 5

    frozen = freeze(session)
    assert frozen.fields == ("id", "room", "note", "amount", "parts", "each")
    assert frozen.keys == revision.keys and frozen.generation == revision.generation

    table = _csv(rows_csv(frozen))
    assert table[0] == list(frozen.fields)
    assert [int(r[0]) for r in table[1:]] == shown
    assert table[1][3] == str(BIG)  # every digit of the 30-digit amount
    assert table[2][2].startswith("'=cmd")  # not evaluated by a spreadsheet
    assert table[2][5] == "2.5" and table[5][5] == ""  # 12.50 / 5; missing input

    copied = list(csv.reader(io.StringIO(rows_tsv(frozen)), dialect="excel-tab"))
    assert [int(r[0]) for r in copied[1:]] == shown and copied[2][2].startswith("=cmd")

    sheets = _xlsx(write_xlsx(frozen, tmp_path))
    rows = sheets["Snapshot"]
    assert rows[0] == list(frozen.fields) and [r[0] for r in rows[1:]] == shown
    assert rows[1][3] == str(BIG)  # text: a 64-bit float would lose the cents
    assert rows[2][3] == 12.5 and rows[2][5] == 2.5
    assert rows[2][2] == "=cmd|' /C calc'!A0"  # stored as text, not as a formula

    document = write_html(frozen, tmp_path).read_text(encoding="utf-8")
    cells = _html_rows(document)
    assert [int(r[0]) for r in cells] == shown and cells[0][3] == str(BIG)
    assert "5 rows" in document


@pytest.mark.anyio
async def test_snapshots_say_what_the_rows_are(app_loop, tmp_path) -> None:
    view = ViewState(
        search="lab",
        column_filters={
            "parts": {"filterType": "number", "type": "greaterThan", "filter": 1}
        },
        sort=({"colId": "amount", "sort": "desc"},),
        selected_keys=frozenset({"[3]", "[4]", "[1]"}),
    )
    session = await _session(view)
    session.analysis.scope = "selected"
    session.source.pending = Draft(updated={"[3]": {"amount": Decimal("1.00")}})
    await session.touch()

    frozen = freeze(session)
    about = dict(frozen.details)

    assert [row["id"] for row in frozen.rows] == [4, 3]  # row 1 is not a Lab row
    assert about["Rows"] == (
        "Selected rows · 2 rows of 2 matching · Preview (unsaved edits)"
    )
    assert about["Data"].startswith("Preview: includes edits that are not saved")
    assert frozen.summary == about["Rows"]
    assert about["Filters keep"] == "2 of 6 rows"
    assert about["Search"] == "lab"
    assert about["Column filters"] == "parts > 1"
    assert about["Sort"] == "amount descending"
    assert about["Calculated column each [EUR]"] == "= amount / parts"
    assert about["Sheet"] == "Readings" and about["Analysis"] == "Per part"

    sheets = _xlsx(write_xlsx(frozen, tmp_path))
    assert dict(sheets["About"]) == about
    document = write_html(frozen, tmp_path).read_text(encoding="utf-8")
    for label, text in frozen.details:
        assert f"<th>{label}</th>" in document
        from html import escape

        assert escape(text) in document


@pytest.mark.anyio
async def test_invalid_rows_are_empty_and_counted(app_loop) -> None:
    session = await _session()
    frozen = freeze(session)
    about = dict(frozen.details)
    by_id = {row["id"]: row for row in frozen.rows}

    assert by_id[2]["each"] is None  # 7.25 / 0
    assert by_id[3]["each"] is None  # no amount: missing, not invalid
    assert about["Calculated column each [EUR]"] == (
        "= amount / parts — 1 invalid row, left empty"
    )
    assert about["Data"] == "Saved data" and "Search" not in about


@pytest.mark.anyio
async def test_group_statistics_use_the_same_rows(app_loop, tmp_path) -> None:
    view = ViewState(
        column_filters={"id": {"filterType": "number", "type": "notEqual", "filter": 4}}
    )
    session = await _session(view)
    frozen = freeze(session)

    stats = _xlsx(write_xlsx(frozen, tmp_path))["Statistics"]
    header, lines = stats[0], [dict(zip(stats[0], row)) for row in stats[1:]]
    assert header[:7] == [
        "Group",
        "Field",
        "Unit",
        "Rows",
        "Valid",
        "Missing",
        "Invalid",
    ]
    by_group = {line["Group"]: line for line in lines}
    hall = [r["amount"] for r in frozen.rows if r["room"] == "Hall"]
    lab = [
        r["amount"]
        for r in frozen.rows
        if r["room"] == "Lab" and r["amount"] is not None
    ]
    hall_line = next(v for k, v in by_group.items() if "Hall" in k)
    lab_line = next(v for k, v in by_group.items() if "Lab" in k)
    assert hall_line["Sum"] == float(sum(hall)) == 16.75 and hall_line["Rows"] == 3
    assert lab_line["Sum"] == float(sum(lab)) == 9.75
    assert (lab_line["Rows"], lab_line["Valid"], lab_line["Missing"]) == (2, 1, 1)


# -- one revision per file -------------------------------------------------------


@pytest.mark.anyio
async def test_a_filter_changed_during_the_export_does_not_reach_the_file(
    app_loop, tmp_path
) -> None:
    session = await _session()
    frozen = freeze(session)  # the user clicks Export: six rows are on screen
    assert len(frozen.rows) == 6

    written: dict[str, object] = {}
    may_write = threading.Event()

    def slow_writer() -> None:
        may_write.wait(5)
        written["xlsx"] = write_xlsx(frozen, tmp_path)
        written["html"] = write_html(frozen, tmp_path)

    writer = threading.Thread(target=slow_writer)
    writer.start()
    # While the file is being written: a filter, an edit and a reread.
    session.source.view = ViewState(search="hall")
    session.source.pending = Draft(updated={"[1]": {"amount": Decimal("99.00")}})
    session.source.results = [_measurements(), Rows(["id"], [{"id": 9}])]
    await session.touch()
    assert [r["id"] for r in session.snapshot.revision.rows] == [1, 2, 5]
    await session.refresh()
    may_write.set()
    await asyncio.to_thread(writer.join)

    sheets = _xlsx(written["xlsx"])
    rows, about = sheets["Snapshot"], dict(sheets["About"])
    assert [r[0] for r in rows[1:]] == [1, 2, 3, 4, 5, 6]
    assert rows[1][3] == 12.5  # not the 99.00 typed afterwards
    assert (
        about["Rows"] == "All filtered rows · 6 rows" and about["Data"] == "Saved data"
    )
    assert "Search" not in about
    assert len(_html_rows(written["html"].read_text(encoding="utf-8"))) == 6
    # The next export is the new result, complete and consistent in itself.
    later = freeze(session)
    assert later.generation > frozen.generation
    assert dict(later.details)["Rows"].startswith(
        f"All filtered rows · {len(later.rows)} rows"
    )


@pytest.mark.anyio
async def test_an_export_during_a_recomputation_is_the_result_still_on_screen(
    app_loop, tmp_path, monkeypatch
) -> None:
    """Review of 427e9ed, point 2: 20 must never be exported beside "x 3"."""
    monkeypatch.setattr(live, "_BUILD_IN_THREAD_ABOVE", -1)  # compute in a thread
    formula = FormulaField(name="result", expression="value * 2")
    analysis = AnalysisSpec(name="Scaled", formulas=[formula])
    analysis.statistics.fields = [FieldRef.formula(formula.id)]
    analysis.statistics.percentiles = [0.5]
    source = ScriptedSource(Rows(["id", "value"], [{"id": 1, "value": 10}]))
    source.title = "Readings"
    session = AnalysisSession(source, analysis)
    await session.refresh()
    assert session.snapshot.revision.rows[0]["result"] == 20

    # The next computation is held half-way, as a slow one would be.
    entered, release = threading.Event(), threading.Event()
    original = session._build

    def held(*arguments):
        entered.set()
        release.wait(10)
        return original(*arguments)

    monkeypatch.setattr(session, "_build", held)

    def exported() -> tuple[dict, dict, str]:
        frozen = freeze(session)
        sheets = _xlsx(write_xlsx(frozen, tmp_path))
        rows = sheets["Snapshot"]
        values = dict(zip(rows[0], rows[1], strict=True))
        return (
            values,
            dict(sheets["About"]),
            write_html(frozen, tmp_path).read_text("utf-8"),
        )

    # The user changes the formula, the percentile, the search and the scope...
    formula.expression = "value * 3"
    analysis.statistics.percentiles = [0.9]
    analysis.scope = "page"
    source.view = ViewState(search="1")
    recomputing = asyncio.create_task(session.touch())
    assert await asyncio.to_thread(entered.wait, 10)
    # ...and exports while the new result is not there yet: the screen shows 20.
    values, about, document = exported()
    assert values["result"] == 20
    assert about["Calculated column result"] == "= value * 2"
    assert about["Rows"] == "All filtered rows · 1 row" and "Search" not in about
    assert "value * 2" in document and "value * 3" not in document
    assert _html_rows(document)[0][2] == "20"
    statistics = _xlsx(write_xlsx(freeze(session), tmp_path))["Statistics"]
    assert "P50" in statistics[0] and "P90" not in statistics[0]

    release.set()
    await recomputing
    values, about, document = exported()
    assert values["result"] == 30
    assert about["Calculated column result"] == "= value * 3"
    assert about["Rows"] == "Current page · 1 row of 1 matching"
    assert about["Search"] == "1"
    assert "value * 3" in document and "value * 2" not in document
    assert _html_rows(document)[0][2] == "30"
    statistics = _xlsx(write_xlsx(freeze(session), tmp_path))["Statistics"]
    assert "P90" in statistics[0] and "P50" not in statistics[0]


@pytest.mark.anyio
async def test_nothing_is_exported_without_a_result_or_after_the_end(app_loop) -> None:
    source = ScriptedSource(_measurements())
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    assert freeze(session) is None
    await session.refresh()
    assert freeze(session) is not None
    session.end()
    assert freeze(session) is None


# -- wording of grid filters -----------------------------------------------------


@pytest.mark.parametrize(
    ("model", "words"),
    [
        ({"type": "equals", "filter": 1}, "= 1"),
        ({"type": "contains", "filter": "Rome"}, "contains Rome"),
        ({"type": "inRange", "filter": 1, "filterTo": 9}, "between 1 and 9"),
        (
            {"type": "inRange", "dateFrom": "2026-01-01", "dateTo": "2026-01-31"},
            "between 2026-01-01 and 2026-01-31",
        ),
        ({"type": "blank"}, "is empty"),
        ({"type": "notBlank"}, "is not empty"),
        ({"values": ["A", None]}, "one of A, (empty)"),
        (
            {
                "operator": "OR",
                "conditions": [
                    {"type": "lessThan", "filter": 2},
                    {"type": "greaterThanOrEqual", "filter": 8},
                ],
            },
            "< 2 or ≥ 8",
        ),
    ],
)
def test_a_column_filter_is_described_in_words(model, words) -> None:
    assert describe_filter(model) == words


# -- the sheet's own copy and export ----------------------------------------------


def test_the_sheet_copies_the_rows_it_is_given_not_the_whole_page(
    metadata, monkeypatch
) -> None:
    from dbvisual.app.query_builder import build_queryspec
    from dbvisual.app.sheet_service import build_view

    spec = build_queryspec(metadata, "customers", ["name", "city"], [])
    grid = _headless_grid(
        monkeypatch,
        build_view(spec, metadata),
        [
            {"id": 1, "name": "Ann", "city": "Rome"},
            {"id": 2, "name": "Bob", "city": "Pisa"},
            {"id": 3, "name": "Cy", "city": "Rome"},
        ],
    )
    # What the browser reported as shown: filtered to Rome, sorted by name desc.
    shown = [grid.rows[2], grid.rows[0]]
    lines = grid.to_tsv(shown).splitlines()
    assert [line.split("\t")[1] for line in lines[1:]] == ["Cy", "Ann"]
    assert len(grid.to_tsv().splitlines()) == 4  # the default stays every row
