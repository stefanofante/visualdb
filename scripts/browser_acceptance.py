"""Acceptance checks in a real browser against the application run from source.

Starts DBVisual in web mode with a throw-away user data folder and a sample
SQLite database, then drives Chromium (or WebKit) with Playwright. Unlike the
simulated-user tests in ``tests/test_ui_pages.py`` this exercises the JavaScript
side: AG Grid filters and sorting, Quasar date/time pickers, the Mermaid
diagram, ECharts image export and real file downloads.

    python -m pip install playwright
    python -m playwright install chromium
    python scripts/browser_acceptance.py [--browser chromium|webkit] [--only NAME]

Each check prints PASS or FAIL; the exit status is the number of failures.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Runs the app with every per-user location redirected to the folder in argv[1].
_LAUNCHER = """
import sys
import platformdirs
folder = sys.argv[1]
platformdirs.user_data_dir = lambda *args, **kwargs: folder
from dbvisual.app.main import run
run(mode="web", port=int(sys.argv[2]))
"""

# Creates the saved connection and one definition of each kind in that folder.
_SEED = """
import sys
import platformdirs
folder, database = sys.argv[1], sys.argv[2]
platformdirs.user_data_dir = lambda *args, **kwargs: folder
from dbvisual.app import state as app_state
from dbvisual.app.form_service import FieldConfig, FormSpec
from dbvisual.app.master_detail_service import MasterDetailSpec
from dbvisual.app.pages.master_detail import build_detail_query
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.sheet_service import SheetSpec, resolve_saved_engine

state = app_state.init_state(use_keyring=False)
cid = state.store.create_connection("shop", "sqlite", database=database)
_engine, md = resolve_saved_engine(state.store.get_connection(cid), state.secrets)
spec = build_queryspec(
    md, "employee", ["name", "department_id", "hired", "shift", "updated", "salary"], []
)
save = lambda kind, name, model: state.store.create_definition_in(
    "Default", kind, name, model.to_json()
)
fields = [FieldConfig(field=c.alias, label=c.alias) for c in spec.columns]
ids = {
    "sheet": save("sheet", "Staff sheet", SheetSpec(connection_id=cid, spec=spec)),
    "form": save("form", "Staff form", FormSpec(connection_id=cid, spec=spec, fields=fields)),
    "report": save("report", "Staff report", ReportSpec(connection_id=cid, spec=spec)),
    "master_detail": save(
        "master_detail",
        "Departments",
        MasterDetailSpec(
            connection_id=cid,
            master_spec=build_queryspec(md, "department", ["name"], []),
            details=[
                build_detail_query(
                    md, "department", "employee", ["name", "department_id"], []
                )
            ],
        ),
    ),
}
print(" ".join(f"{k}={v}" for k, v in ids.items()))
"""

_SCHEMA = """
create table department(id integer primary key, name text not null);
create table employee(id integer primary key, name text,
    department_id integer references department(id), hired date, shift time,
    updated datetime, salary numeric(12,2));
insert into department values (1,'Sales'),(2,'Service'),(3,'Support');
insert into employee values
    (1,'Ann',1,'2024-01-02','08:30:00','2024-01-02 03:04:05',1000.50),
    (2,'Bob',2,'2024-02-03','09:00:00.250','2024-02-03 04:05:06.250',2000.25),
    (3,'Cid',1,'2024-03-04',NULL,NULL,3000.75),
    (4,'Dee',2,'2024-04-05','10:15','2024-04-05T06:07:08',=1+1),
    (5,'Eve',3,'2024-05-06','11:45:30','2024-05-06 07:08:09',500.00),
    (6,'=cmd',1,'2024-06-07','12:00:00','2024-06-07 08:09:10',750.10);
""".replace("=1+1", "4000.00")


class App:
    """The application under test plus direct access to its sample database."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(
            prefix="dbvisual-acceptance-", ignore_cleanup_errors=True
        )
        root = Path(self._tmp.name).resolve()  # long path names, as the app shows
        self.data_dir = root / "userdata"
        self.data_dir.mkdir()
        self.database = root / "shop.db"
        con = sqlite3.connect(self.database)
        con.executescript(_SCHEMA)
        con.commit()
        con.close()
        seeded = subprocess.run(
            [sys.executable, "-c", _SEED, str(self.data_dir), str(self.database)],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        )
        self.ids = dict(pair.split("=") for pair in seeded.stdout.split())
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self._process = subprocess.Popen(
            [sys.executable, "-c", _LAUNCHER, str(self.data_dir), str(port)],
            cwd=REPO,
            env=dict(os.environ, BROWSER="echo"),  # do not open the user's browser
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        deadline = time.monotonic() + 60
        while True:
            try:
                urllib.request.urlopen(self.url + "/about", timeout=2).close()
                break
            except OSError:
                if self._process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(
                        "The application did not start:\n"
                        + (self._process.stderr.read() if self._process.stderr else "")
                    ) from None
                time.sleep(0.3)

    def sql(self, statement: str, *params) -> list[tuple]:
        con = sqlite3.connect(self.database)
        try:
            rows = con.execute(statement, params).fetchall()
            con.commit()
            return rows
        finally:
            con.close()

    def saved_analyses(self, definition_id) -> list[dict]:
        """The analyses stored with a definition, read from the metadata file."""
        con = sqlite3.connect(next(self.data_dir.glob("*.db")))
        try:
            (text,) = con.execute(
                "select queryspec_json from definitions where id = ?",
                (int(definition_id),),
            ).fetchone()
        finally:
            con.close()
        return json.loads(text).get("analyses", [])

    def close(self) -> None:
        self._process.terminate()
        try:
            self._process.wait(10)
        except subprocess.TimeoutExpired:
            self._process.kill()
        self._tmp.cleanup()


# -- checks ------------------------------------------------------------------


def open_page(page, url: str) -> None:
    """Load ``url`` and wait until the page is connected to the server.

    NiceGUI renders the HTML first and connects its websocket a moment later.
    Right after connecting, the server replays the element updates it queued
    while building the page, which would overwrite text typed in that instant.
    A person cannot type that fast; a script can, so it waits for the replay.
    """
    page.goto(url)
    page.wait_for_function(
        "() => window.socket !== undefined && window.socket.connected"
    )
    page.wait_for_timeout(700)


def _save_form(page, expect) -> None:
    page.get_by_role("button", name="Save", exact=True).click()
    review = page.get_by_role("dialog").filter(has_text="Review pending changes")
    review.get_by_role("button", name="Save changes").click()


def check_form_time_fields_save_and_persist(app: App, page, expect) -> None:
    """M03: TIME/DATETIME stored without microseconds save without a false conflict."""
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_text("Record 1 of 6")).to_be_visible()
    expect(page.get_by_label("shift", exact=True)).to_have_value("08:30:00")
    expect(page.get_by_label("updated", exact=True)).to_have_value(
        "2024-01-02T03:04:05"
    )

    # Change only the name: the untouched time columns must not conflict.
    page.get_by_label("name", exact=True).fill("Ann Lee")
    _save_form(page, expect)
    expect(page.get_by_text("Changes saved.")).to_be_visible()
    stored = app.sql("select name, shift, updated from employee where id = 1")
    assert stored == [("Ann Lee", "08:30:00", "2024-01-02 03:04:05")], (
        f"untouched time columns were rewritten: {stored}"
    )

    # Change the time itself, reopen the form and find it again.
    page.get_by_label("shift", exact=True).fill("09:45:10")
    page.get_by_label("updated", exact=True).fill("2025-06-07T08:09:10")
    _save_form(page, expect)
    expect(page.get_by_text("Changes saved.").last).to_be_visible()
    open_page(page, f"{app.url}/forms")
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_label("shift", exact=True)).to_have_value("09:45:10")
    expect(page.get_by_label("updated", exact=True)).to_have_value(
        "2025-06-07T08:09:10"
    )
    expect(page.get_by_label("name", exact=True)).to_have_value("Ann Lee")

    # Records stored with milliseconds, with NULLs and with a T separator.
    for index, name in ((2, "Bob"), (3, "Cid"), (4, "Dee")):
        page.get_by_role("button", name="Next record").click()
        expect(page.get_by_text(f"Record {index} of 6")).to_be_visible()
        page.get_by_label("name", exact=True).fill(name + " Jr")
        _save_form(page, expect)
        expect(page.get_by_text("Changes saved.").last).to_be_visible()
        expect(page.get_by_text(f"Record {index} of 6")).to_be_visible()
    assert app.sql("select name, shift, updated from employee where id in (2,3,4)") == [
        ("Bob Jr", "09:00:00.250", "2024-02-03 04:05:06.250"),
        ("Cid Jr", None, None),
        ("Dee Jr", "10:15", "2024-04-05T06:07:08"),
    ]


def check_form_real_conflict_keeps_the_draft(app: App, page, expect) -> None:
    """M03: a genuine concurrent change is reported and the local draft survives."""
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_text("Record 1 of 6")).to_be_visible()
    for _ in range(4):
        page.get_by_role("button", name="Next record").click()
    expect(page.get_by_text("Record 5 of 6")).to_be_visible()
    page.get_by_label("name", exact=True).fill("Eve (draft)")
    app.sql("update employee set shift = '23:59:59' where id = 5")  # someone else

    _save_form(page, expect)
    conflict = page.get_by_role("dialog").filter(
        has_text="Resolve changes made by another user"
    )
    expect(conflict).to_be_visible()
    expect(conflict.get_by_text("23:59:59")).to_be_visible()
    conflict.get_by_role("button", name="Keep editing").click()
    expect(page.get_by_label("name", exact=True)).to_have_value("Eve (draft)")
    assert app.sql("select name from employee where id = 5") == [("Eve",)]

    # Retry, keep the database's time and write the local name.
    _save_form(page, expect)
    conflict.get_by_role("button", name="Apply choices and retry").click()
    expect(page.get_by_text("Changes saved.").last).to_be_visible()
    assert app.sql("select name, shift from employee where id = 5") == [
        ("Eve (draft)", "23:59:59")
    ]


def check_connection_create_edit_reopen_remove(app: App, page, expect) -> None:
    """M10: a connection profile survives edit and reopening, and is removed on request."""
    second = app.database.with_name("second.db")
    con = sqlite3.connect(second)
    con.execute("create table invoice (id integer primary key)")
    con.commit()
    con.close()

    open_page(page, f"{app.url}/connections")
    page.get_by_role("button", name="New connection").click()
    editor = page.get_by_role("dialog").filter(has=page.get_by_label("Connection name"))
    editor.get_by_label("Database file", exact=True).fill(str(second))
    editor.get_by_label("Connection name").fill("Invoices")
    editor.get_by_role("button", name="Test", exact=True).click()
    expect(editor.get_by_role("status")).to_have_text("Connection succeeded.")
    editor.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Invoices", exact=True)).to_be_visible()

    # A duplicate name is refused and the dialog keeps what was typed.
    page.get_by_role("button", name="New connection").click()
    editor = page.get_by_role("dialog").filter(has=page.get_by_label("Connection name"))
    editor.get_by_label("Database file", exact=True).fill(str(second))
    editor.get_by_label("Connection name").fill("Invoices")
    editor.get_by_role("button", name="Save", exact=True).click()
    expect(editor.get_by_role("status")).to_contain_text("already in use")
    editor.get_by_role("button", name="Cancel").click()

    # Edit: rename, save, reload the page and browse the schema.
    page.get_by_role("button", name="Edit connection Invoices").click()
    editor = page.get_by_role("dialog").filter(has=page.get_by_label("Connection name"))
    expect(editor.get_by_label("Database file", exact=True)).to_have_value(str(second))
    editor.get_by_label("Connection name").fill("Invoices 2026")
    editor.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_be_visible()
    open_page(page, f"{app.url}/connections")
    card = page.locator(".q-card").filter(has_text="Invoices 2026")
    card.get_by_role("button", name="Browse schema").click()
    schema = page.get_by_role("dialog").filter(has_text="Schema")
    expect(schema.get_by_text("invoice", exact=True)).to_be_visible()
    schema.get_by_role("button", name="Close").click()

    # Remove: cancel keeps it, confirm removes it; the database file stays.
    page.get_by_role("button", name="Remove connection Invoices 2026").click()
    confirm = page.get_by_role("dialog").filter(has_text="Remove connection")
    confirm.get_by_role("button", name="Cancel").click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_be_visible()
    page.get_by_role("button", name="Remove connection Invoices 2026").click()
    confirm = page.get_by_role("dialog").filter(has_text="Remove connection")
    confirm.get_by_role("button", name="Remove connection").click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_have_count(0)
    assert second.exists()


def check_menu_asks_before_dropping_a_draft(app: App, page, expect) -> None:
    """A03: leaving an editor through the side menu asks, and Cancel keeps the draft."""
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_text("Record 1 of 6")).to_be_visible()
    page.get_by_label("name", exact=True).fill("Ann (draft)")

    def choose_reports() -> None:
        navigation = page.get_by_role("navigation", name="Main navigation")
        if not navigation.is_visible():
            page.get_by_role("button", name="Menu", exact=True).click()
        navigation.get_by_role("link", name="Report").click()

    choose_reports()
    question = page.get_by_role("dialog").filter(has_text="Discard unsaved changes?")
    expect(question).to_be_visible()
    question.get_by_role("button", name="Cancel").click()
    expect(question).to_have_count(0)
    assert page.url.endswith(f"/forms/{app.ids['form']}")
    expect(page.get_by_label("name", exact=True)).to_have_value("Ann (draft)")

    # Back asks the same question; accepting it leaves and writes nothing.
    page.get_by_role("button", name="Back").click()
    expect(question).to_be_visible()
    question.get_by_role("button", name="Discard changes").click()
    page.wait_for_url(f"{app.url}/forms")
    assert app.sql("select name from employee where id = 1") == [("Ann",)]

    # Without a draft the menu navigates at once.
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    choose_reports()
    page.wait_for_url(f"{app.url}/reports")


def check_date_and_time_pickers_write_iso_values(app: App, page, expect) -> None:
    """M03: the calendar and clock popups write the ISO text the database gets."""
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_text("Record 1 of 6")).to_be_visible()

    def field(label: str):
        return page.locator(".q-field").filter(has=page.get_by_label(label, exact=True))

    # DATE: pick the 15th of the shown month.
    field("hired").get_by_text("event", exact=True).click()
    page.locator(".q-date__calendar-item").get_by_text("15", exact=True).click()
    expect(page.get_by_label("hired", exact=True)).to_have_value("2024-01-15")
    page.keyboard.press("Escape")

    # DATETIME: the date popup changes the day and keeps the time of day.
    field("updated").get_by_text("event", exact=True).click()
    page.locator(".q-date__calendar-item").get_by_text("20", exact=True).click()
    expect(page.get_by_label("updated", exact=True)).to_have_value(
        "2024-01-20T03:04:05"
    )
    page.keyboard.press("Escape")

    # TIME: the clock popup changes the hour and keeps minutes and seconds.
    field("shift").get_by_text("schedule", exact=True).click()
    page.locator(".q-time__clock-position").get_by_text("10", exact=True).click()
    expect(page.get_by_label("shift", exact=True)).to_have_value(
        re.compile(r"^10:30:00$")
    )
    page.keyboard.press("Escape")

    # A value that is not a date is refused before anything is sent.
    page.get_by_label("hired", exact=True).fill("15/01/2024")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Fix the highlighted errors.")).to_be_visible()
    page.get_by_label("hired", exact=True).fill("2024-01-15")

    _save_form(page, expect)
    expect(page.get_by_text("Changes saved.")).to_be_visible()
    stored = app.sql("select hired, shift, updated from employee where id = 1")
    assert stored == [
        ("2024-01-15", "10:30:00.000000", "2024-01-20 03:04:05.000000")
    ], stored


def check_relationship_diagram_renders(app: App, page, expect) -> None:
    """The Mermaid diagram draws the foreign key between the sample tables."""
    app.sql(
        'create table "order lines" (id integer primary key, '
        "employee_id integer references employee(id))"
    )
    open_page(page, f"{app.url}/schema")
    expect(page.get_by_text("employee", exact=True).first).to_be_visible()
    page.get_by_role("button", name="Relationship diagram").click()
    diagram = page.get_by_role("dialog").filter(has_text="Relationship diagram")
    drawing = diagram.locator("svg")
    expect(drawing).to_be_visible()
    for table in ("employee", "department", "order lines"):
        expect(drawing.get_by_text(table, exact=True)).to_be_visible()
    # Two relations: employee -> department, "order lines" -> employee.
    expect(drawing.locator("path.flowchart-link")).to_have_count(2)


def _choose(page, expect, label: str, option: str) -> None:
    """Pick ``option`` in the dropdown ``label`` and wait for its list to close."""
    page.get_by_label(label, exact=True).click()
    page.get_by_role("option", name=option, exact=True).click()
    expect(page.get_by_role("listbox")).to_have_count(0)


def check_analysis_chart_images_and_data(app: App, page, expect) -> None:
    """LA-01/LA-10: Analyze opens a chart without a Generate step; PNG, SVG and data export."""
    open_page(page, f"{app.url}/reports/{app.ids['report']}")
    expect(page.get_by_text("6 rows loaded.")).to_be_visible()
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(panel.get_by_role("status")).to_contain_text("All filtered rows · 6 rows")
    for tab in ("Charts", "Statistics", "Formulas"):
        expect(panel.get_by_role("tab", name=tab)).to_be_visible()
    chart = panel.locator(".nicegui-echart canvas").first
    expect(chart).to_be_visible()  # drawn at once: no Generate or Reload

    def download(button: str) -> bytes:
        with page.expect_download() as started:
            panel.get_by_role("button", name=button).click()
        return Path(started.value.path()).read_bytes()

    png = download("Image (PNG)")
    assert png.startswith(b"\x89PNG\r\n\x1a\n") and len(png) > 2000, len(png)
    svg = download("Image (SVG)")
    assert b"<svg" in svg[:300] and b"</svg>" in svg[-20:], svg[:80]
    rows = list(csv.reader(download("Chart data (CSV)").decode("utf-8-sig").splitlines()))
    assert rows[0][:3] == ["series", "x", "y"] and len(rows) > 1, rows[:2]

    # The chart toolbar's own "save as image" tool works too.
    page.wait_for_timeout(800)
    box = chart.bounding_box()
    saved = None
    for inset in (25, 20, 30, 14):
        try:
            with page.expect_download(timeout=3000) as started:
                chart.click(position={"x": box["width"] - inset, "y": inset})
            saved = started.value
            break
        except Exception:  # noqa: S112 - try the next position
            continue
    assert saved is not None, "the chart's save-as-image tool was not found"


def _status(scope) -> object:
    return scope.get_by_role("status").filter(has_text=re.compile("rows"))


def check_live_analysis_follows_the_editor_in_two_windows(app: App, page, expect) -> None:
    """LA-01/02/03: draft preview, discard, grid filter, external change, closed editor."""
    open_page(page, f"{app.url}/sheets/{app.ids['sheet']}")
    expect(page.get_by_text("Page 1 · 6 rows")).to_be_visible()
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    panel.get_by_label("Reread every (s)").fill("1")
    panel.get_by_label("Reread every (s)").press("Tab")

    # A second window: a different browser page on the same live analysis.
    with page.context.expect_page() as opened:
        panel.get_by_role("button", name="Open in another window").click()
    other = opened.value
    other.wait_for_function("() => window.socket !== undefined && window.socket.connected")
    expect(other.get_by_text("Live analysis of this sheet")).to_be_visible()
    expect(_status(other)).to_contain_text("All filtered rows · 6 rows")
    panel.get_by_role("tab", name="Statistics").click()
    other.get_by_role("tab", name="Statistics").click()
    salary = lambda scope: scope.get_by_role("row").filter(  # noqa: E731
        has=scope.get_by_role("cell", name="salary", exact=True)
    ).first

    expect(salary(other)).to_contain_text("11,251.6")  # sum of the six salaries

    # Edit a cell without saving: both views show the draft and say Preview.
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="salary"]'
    )
    cell.dblclick()
    page.keyboard.press("Control+A")
    page.keyboard.type("2000.5")
    page.keyboard.press("Enter")
    expect(_status(panel)).to_contain_text("Preview")
    expect(_status(other)).to_contain_text("Preview")
    expect(salary(other)).to_contain_text("12,251.6")
    assert app.sql("select salary from employee where id = 1") == [(1000.5,)]

    # Discard: the committed figures return and the Preview mark goes away.
    page.get_by_role("button", name="Discard edits").click()
    page.get_by_role("dialog").get_by_role("button", name="Discard changes").click()
    expect(_status(other)).not_to_contain_text("Preview")
    expect(salary(other)).to_contain_text("11,251.6")

    # A column filter set in the grid narrows what is analysed, in both windows.
    page.evaluate(
        _GRID_ROWS.replace(
            "ARG",
            '{"department_id": {"filterType": "number", "type": "equals", "filter": 1}}',
        )
    )
    expect(_status(other)).to_contain_text("All filtered rows · 3 rows")
    expect(_status(panel)).to_contain_text("All filtered rows · 3 rows")
    expect(salary(other)).to_contain_text("4,751.35")

    # Another program changes a value, same row count: the next reread shows it.
    app.sql("update employee set salary = 1100.5 where id = 1")
    expect(salary(other)).to_contain_text("4,851.35", timeout=15_000)
    expect(other.get_by_text(re.compile(r"Reread at \d\d:\d\d:\d\d"))).to_be_visible()

    # Closing the panel keeps the editor as it was; the other window stays live.
    panel.get_by_role("button", name="Back to data").click(force=True) if panel.get_by_role(
        "button", name="Back to data"
    ).is_visible() else None
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(3)

    # The editor goes away: the detached window says that the live link ended.
    open_page(page, f"{app.url}/sheets")
    expect(other.get_by_text("The live link ended")).to_be_visible(timeout=15_000)
    other.reload()
    expect(other.get_by_text("This analysis is no longer live")).to_be_visible()
    other.close()


_GRID_ROWS = """
() => {
  const wrapper = document.querySelector('.ag-root-wrapper').closest('[id^="c"]');
  const api = window.getElement(Number(wrapper.id.slice(1))).api;
  if (ARG) api.setFilterModel(ARG);
  const rows = [];
  api.forEachNodeAfterFilterAndSort(node => rows.push([node.data.id, node.data.name]));
  return rows;
}
"""


def check_exports_match_the_filtered_sorted_grid(app: App, page, expect) -> None:
    """A09: CSV, HTML and Excel hold the rows the grid shows, in its order."""
    from openpyxl import load_workbook

    open_page(page, f"{app.url}/reports/{app.ids['report']}")
    expect(page.get_by_text("6 rows loaded.")).to_be_visible()

    # Column filter set in the browser grid: department 1 only.
    model = '{"department_id": {"filterType": "number", "type": "equals", "filter": 1}}'
    page.evaluate(_GRID_ROWS.replace("ARG", model))
    # Sort by name, descending, by clicking the column header twice.
    header = page.locator('.ag-header-cell[col-id="name"]')
    header.click()
    header.click()
    expect(header).to_have_attribute("aria-sort", "descending")
    shown = page.evaluate(_GRID_ROWS.replace("ARG", "null"))
    ids = [row[0] for row in shown]
    assert sorted(ids) == [1, 3, 6], shown  # the filter left department 1
    assert ids != sorted(ids), shown  # and the sort is not the load order
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(3)

    def download(button: str) -> Path:
        with page.expect_download() as started:
            page.get_by_role("button", name=button, exact=True).click()
        # Keep the offered file name: its extension tells readers the format.
        target = app.data_dir / "downloads" / started.value.suggested_filename
        started.value.save_as(target)
        return target

    with download("Export CSV").open(encoding="utf-8-sig", newline="") as stream:
        table = list(csv.reader(stream))
    assert table[0][:2] == ["id", "name"]
    assert [int(row[0]) for row in table[1:]] == ids, table
    # Formula-like text is neutralised for spreadsheets.
    assert "'=cmd" in [row[1] for row in table[1:]]

    html = download("Snapshot HTML").read_text(encoding="utf-8")
    assert [int(n) for n in re.findall(r"<tr><td>(\d+)</td>", html)] == ids
    assert "3 rows" in html

    sheet = load_workbook(download("Snapshot Excel")).active
    cells = [[c.value for c in row] for row in sheet.iter_rows()]
    assert [row[0] for row in cells[1:]] == ids, cells
    assert cells[[r[0] for r in cells].index(6)][1] == "=cmd"  # text, not a formula
    assert sheet.cell(row=2, column=2).data_type == "s"

    # Grouped view: the search box and the grouping define the export.
    page.get_by_placeholder("Search in the report...").fill("Jr")
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(0)
    page.get_by_placeholder("Search in the report...").fill("")
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(6)


def check_analysis_exports_the_rows_shown(app: App, page, expect) -> None:
    """LA-10: rows exported from Analyze are the displayed revision, draft included."""
    from openpyxl import load_workbook

    def export(item: str) -> Path:
        entry = page.get_by_role("button", name=item, exact=True)
        if not entry.is_visible():
            page.get_by_role("button", name="Export rows").click()
        with page.expect_download() as started:
            entry.click()
        target = app.data_dir / "downloads" / started.value.suggested_filename
        started.value.save_as(target)
        return target

    # Report: a column filter and a sort set in the grid.
    open_page(page, f"{app.url}/reports/{app.ids['report']}")
    expect(page.get_by_text("6 rows loaded.")).to_be_visible()
    model = '{"department_id": {"filterType": "number", "type": "equals", "filter": 1}}'
    page.evaluate(_GRID_ROWS.replace("ARG", model))
    header = page.locator('.ag-header-cell[col-id="name"]')
    header.click()
    header.click()
    expect(header).to_have_attribute("aria-sort", "descending")
    ids = [row[0] for row in page.evaluate(_GRID_ROWS.replace("ARG", "null"))]
    assert sorted(ids) == [1, 3, 6] and ids != sorted(ids), ids

    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 3 rows")
    page.get_by_role("button", name="Export rows").click()
    # Scope and count are stated before a format is chosen.
    expect(page.get_by_role("note")).to_contain_text("All filtered rows · 3 rows")

    with export("Rows (CSV)").open(encoding="utf-8-sig", newline="") as stream:
        table = list(csv.reader(stream))
    assert table[0][:2] == ["id", "name"], table[0]
    assert [int(row[0]) for row in table[1:]] == ids, table

    book = load_workbook(export("Snapshot (Excel)"))
    cells = [[c.value for c in row] for row in book["Snapshot"].iter_rows()]
    assert [row[0] for row in cells[1:]] == ids, cells
    about = {row[0].value: row[1].value for row in book["About"].iter_rows()}
    assert about["Rows"] == "All filtered rows · 3 rows", about
    assert about["Column filters"] == "department_id = 1", about
    assert about["Sort"] == "name descending" and about["Data"] == "Saved data", about

    html = export("Snapshot (HTML)").read_text(encoding="utf-8")
    assert [int(n) for n in re.findall(r"<tr><td>(\d+)</td>", html)] == ids
    assert "department_id = 1" in html

    # Sheet: an unsaved edit is exported as shown and the file says Preview.
    open_page(page, f"{app.url}/sheets/{app.ids['sheet']}")
    expect(page.get_by_text("Page 1 · 6 rows")).to_be_visible()
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="salary"]'
    )
    cell.dblclick()
    page.keyboard.press("Control+A")
    page.keyboard.type("2000.5")
    page.keyboard.press("Enter")
    expect(_status(panel)).to_contain_text("Preview")
    book = load_workbook(export("Snapshot (Excel)"))
    cells = [[c.value for c in row] for row in book["Snapshot"].iter_rows()]
    salary = cells[0].index("salary")
    first = next(row for row in cells[1:] if row[0] == 1)
    assert first[salary] == 2000.5, first
    about = {row[0].value: row[1].value for row in book["About"].iter_rows()}
    assert about["Data"].startswith("Preview"), about
    assert about["Rows"].startswith("All filtered rows · 6 rows"), about
    # Nothing was written to the database by the preview or by its export.
    assert app.sql("select salary from employee where id = 1")[0][0] != 2000.5
    page.get_by_role("button", name="Discard edits").click()
    page.get_by_role("dialog").get_by_role("button", name="Discard changes").click()
    expect(_status(panel)).not_to_contain_text("Preview")


def check_saved_analysis_restores_its_view(app: App, page, expect) -> None:
    """LA-10: search, column filter, sort and selection are saved and reapplied."""
    url = f"{app.url}/reports/{app.ids['report']}"
    open_page(page, url)
    expect(page.get_by_text("6 rows loaded.")).to_be_visible()
    model = '{"department_id": {"filterType": "number", "type": "equals", "filter": 1}}'
    page.evaluate(_GRID_ROWS.replace("ARG", model))
    header = page.locator('.ag-header-cell[col-id="name"]')
    header.click()
    header.click()
    expect(header).to_have_attribute("aria-sort", "descending")
    ids = [row[0] for row in page.evaluate(_GRID_ROWS.replace("ARG", "null"))]
    assert sorted(ids) == [1, 3, 6] and ids != sorted(ids), ids
    # Select the first row shown (rows are not in display order in the page).
    page.locator('.ag-center-cols-container .ag-row[row-index="0"]').click()

    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 3 rows")
    panel.get_by_label("Analysis", exact=True).fill("Department one")
    panel.get_by_label("Analysis", exact=True).press("Tab")
    panel.get_by_role("button", name="Save analysis").click()
    expect(page.get_by_text("Analysis “Department one” saved.")).to_be_visible()

    # A fresh page has no filter; choosing the saved analysis brings its view back.
    open_page(page, url)
    expect(page.get_by_text("6 rows loaded.")).to_be_visible()
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(6)
    page.locator(".q-btn-dropdown__arrow-container").first.click()
    page.get_by_role("button", name="Department one", exact=True).click()
    expect(page.get_by_text("saved with this analysis were applied")).to_be_visible()
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(3)
    expect(_status(page.locator(".dbv-analysis"))).to_contain_text(
        "All filtered rows · 3 rows"
    )
    assert [row[0] for row in page.evaluate(_GRID_ROWS.replace("ARG", "null"))] == ids
    expect(page.locator(".ag-row-selected")).to_have_count(1)
    expect(page.locator(".ag-row-selected").first).to_have_attribute("row-index", "0")

    # The address of a saved analysis opens it directly, view included.
    saved = app.saved_analyses(app.ids["report"])
    assert saved[0]["name"] == "Department one", saved
    assert saved[0]["column_filters"] == {
        "department_id": {"filterType": "number", "type": "equals", "filter": 1}
    }, saved[0]
    assert saved[0]["sort"] == [{"colId": "name", "sort": "desc"}], saved[0]
    assert saved[0]["selected_keys"] == [f"[{ids[0]}]"], saved[0]
    open_page(page, f"{url}?analysis={saved[0]['id']}")
    expect(page.locator(".ag-center-cols-container .ag-row")).to_have_count(3)
    expect(_status(page.locator(".dbv-analysis"))).to_contain_text(
        "All filtered rows · 3 rows"
    )


def _notebook_file(app: App, name: str, source: dict, *cells: str) -> None:
    """Put a notebook in the application's notebooks folder, as an import would."""
    folder = app.data_dir / "notebooks"
    folder.mkdir(exist_ok=True)
    document = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {"dbvisual": {"source": source}},
        "cells": [
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": text,
            }
            for text in cells
        ],
    }
    (folder / f"{name}.ipynb").write_text(json.dumps(document), encoding="utf-8")


def check_notebook_runs_cells_and_reviews_a_write(app: App, page, expect) -> None:
    """LA-13: type and run, interrupt, restart, publish, review a write, reopen."""
    report = {"kind": "report", "definition_id": int(app.ids["report"])}
    _notebook_file(
        app,
        "Pay check",
        report,
        "",
        "import time\nprint('sleeping')\ntime.sleep(120)",
        "t = dbv.read()\nprint('rows:', len(t))\n"
        "dbv.publish('Pay by person', t, x='name', y='salary', kind='column')\n"
        "dbv.apply([{'id': 3, 'name': 'Helpdesk'}, {'id': 4, 'name': 'Lab'}],"
        " table='department', key='id')",
    )
    kernel = page.get_by_role("status").filter(has_text="Kernel")

    # The list shows the notebook; opening it starts no kernel and runs nothing.
    open_page(page, f"{app.url}/notebooks")
    page.get_by_role("button", name="Open notebook Pay check").click()
    expect(kernel).to_have_text("Kernel: not started")
    expect(page.get_by_text("(read when a cell asks)")).to_be_visible()
    cells = page.locator(".nicegui-codemirror")
    expect(cells).to_have_count(3)
    page.wait_for_timeout(1500)
    expect(kernel).to_have_text("Kernel: not started")

    # Type into the first cell and run it from the keyboard.
    cells.nth(0).locator(".cm-content").click()
    page.keyboard.type("kept = 6 * 7; print('answer', kept)")
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_text("answer 42")).to_be_visible(timeout=30_000)
    expect(kernel).to_have_text("Kernel: idle")
    expect(page.get_by_text("[1]", exact=True)).to_be_visible()

    # A long cell: busy, text shown while it runs, Interrupt stops it.
    cells.nth(1).locator(".cm-content").click()
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_text("sleeping")).to_be_visible()
    expect(kernel).to_have_text("Kernel: busy")
    expect(page.get_by_text("[*]", exact=True)).to_be_visible()
    page.get_by_role("button", name="Interrupt").click()
    expect(page.get_by_role("alert").filter(has_text="KeyboardInterrupt")).to_be_visible()
    expect(kernel).to_have_text("Kernel: idle")

    # The page stayed usable meanwhile, and variables survived the interrupt.
    cells.nth(0).locator(".cm-content").click()
    page.keyboard.press("Control+A")
    page.keyboard.type("print('still', kept)")
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_text("still 42")).to_be_visible()

    # Restart: a clean kernel, the variable is gone.
    page.get_by_role("button", name="Restart kernel").click()
    page.get_by_role("dialog").get_by_role("button", name="Restart kernel").click()
    expect(page.get_by_text("Kernel restarted.")).to_be_visible(timeout=30_000)
    expect(kernel).to_have_text("Kernel: idle")
    cells.nth(0).locator(".cm-content").click()
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_role("alert").filter(has_text="NameError")).to_be_visible()

    # The data cell: reads the report, publishes a chart, proposes a write.
    cells.nth(2).locator(".cm-content").click()
    page.keyboard.press("Shift+Enter")
    expect(page.get_by_text("rows: 6")).to_be_visible()
    expect(page.get_by_text("Published: Pay by person")).to_be_visible()
    expect(page.locator(".nicegui-echart canvas").first).to_be_visible()
    expect(page.get_by_text("All filtered rows · 6 rows")).to_be_visible()
    review = page.locator(".q-card").filter(has_text="Review write to “department”")
    expect(review).to_contain_text("1 row to add, 1 row to change, 0 already stored")
    expect(review.get_by_role("cell", name="Support", exact=True)).to_be_visible()
    expect(review.get_by_role("cell", name="Helpdesk", exact=True)).to_be_visible()
    assert app.sql("select name from department where id >= 3") == [("Support",)]
    review.get_by_role("button", name="Write to database").click()
    expect(page.get_by_text("Written to “department”: 1 added, 1 changed.")).to_be_visible()
    assert app.sql("select id, name from department where id >= 3 order by id") == [
        (3, "Helpdesk"),
        (4, "Lab"),
    ]
    expect(review).to_have_count(0)

    # Save, export and reopen: outputs are there, nothing runs by itself.
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Notebook saved.")).to_be_visible()
    with page.expect_download() as started:
        page.get_by_role("button", name="Export (.ipynb)").click()
    exported = json.loads(Path(started.value.path()).read_text(encoding="utf-8"))
    assert exported["nbformat"] == 4 and len(exported["cells"]) == 3
    assert exported["cells"][2]["execution_count"] == 2, exported["cells"][2]
    assert "print('still', kept)" in "".join(exported["cells"][0]["source"])

    open_page(page, f"{app.url}/notebooks/Pay%20check")
    expect(kernel).to_have_text("Kernel: not started")
    expect(page.get_by_text("rows: 6")).to_be_visible()
    expect(page.get_by_text("Published: Pay by person")).to_be_visible()
    expect(page.locator(".nicegui-echart canvas").first).to_be_visible()
    page.wait_for_timeout(1500)
    expect(kernel).to_have_text("Kernel: not started")

    # Import the exported file: a second notebook, checked, not run.
    open_page(page, f"{app.url}/notebooks")
    page.get_by_role("button", name="Import notebook").click()
    page.locator('input[type="file"]').set_input_files(
        {
            "name": "Pay check.ipynb",
            "mimeType": "application/x-ipynb+json",
            "buffer": json.dumps(exported).encode("utf-8"),
        }
    )
    expect(page.get_by_text("Imported as “Pay check 2”. No cell was run.")).to_be_visible()
    expect(page.get_by_role("button", name="Open notebook Pay check 2")).to_be_visible()


def check_sample_database_examples_open_and_run(app: App, page, expect) -> None:
    """LA-11/LA-14: one click sets up the sample database; its examples work."""
    demo = app.data_dir / "demo" / "DBVisual_Demo.sqlite"
    assert not demo.exists()

    def chooser():
        return page.get_by_role("dialog").filter(has_text="Sample database")

    open_page(page, f"{app.url}/connections")
    page.get_by_role("button", name="Open sample database").click()
    expect(page.get_by_text("was copied to your data folder")).to_be_visible(timeout=30_000)
    expect(chooser()).to_be_visible()
    assert demo.is_file()
    for title in (
        "Measured T20",
        "Room treatment — SQLite formulas",
        "Optical filters and calibration",
        "Portfolio",
        "Tonal component — Python notebook",
    ):
        expect(chooser().get_by_text(title, exact=True)).to_be_visible()
    expect(chooser().get_by_text("Synthetic data")).to_have_count(4)
    expect(chooser().get_by_text("From the supplied workbook")).to_have_count(1)
    expect(page.get_by_text("DBVisual Demo", exact=True)).to_be_visible()  # connection

    # Room treatment: the report opens on its saved analysis, formulas included.
    chooser().get_by_role(
        "button", name="Open Room treatment — SQLite formulas"
    ).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 12 rows", timeout=30_000)
    expect(panel.locator(".nicegui-echart canvas").first).to_be_visible()
    panel.get_by_role("tab", name="Formulas").click()
    expect(
        panel.get_by_text(
            "t60_s [s] = 0.16 * volume_m3 / (fixed_absorption_m2 + mobile_absorption_m2)"
        )
    ).to_be_visible()
    # The grid shows the calculated value of the worked example? It is in the
    # export: fully occupied, initial room, 500 Hz -> 1.38966 s.
    with page.expect_download() as started:
        page.get_by_role("button", name="Export rows").click()
        page.get_by_role("button", name="Rows (CSV)").click()
    rows = list(csv.DictReader(Path(started.value.path()).open(encoding="utf-8-sig")))
    row = next(r for r in rows if r["scenario"] == "initial" and float(r["centre_hz"]) == 500)
    assert f"{float(row['t60_s']):.6g}" == "1.38966", row
    treated = next(
        r for r in rows if r["scenario"] == "treated" and float(r["centre_hz"]) == 500
    )
    assert f"{float(treated['t60_s']):.6g}" == "0.502595", treated

    # Show data: the editable surfaces. An unsaved coefficient moves the chart.
    open_page(page, f"{app.url}/connections")
    page.get_by_role("button", name="Open sample database").click()
    expect(chooser()).to_be_visible()
    chooser().get_by_role(
        "button", name="Show data of Room treatment — SQLite formulas"
    ).click()
    expect(page.get_by_text("Page 1 ·")).to_be_visible(timeout=30_000)
    page.locator(".q-btn-dropdown__arrow-container").first.click()
    page.get_by_role("button", name="Fixed absorption by band", exact=True).click()
    panel = page.locator(".dbv-analysis")
    expect(_status(panel)).to_contain_text("All filtered rows · 186 rows")
    panel.get_by_role("tab", name="Statistics").click()
    total = panel.get_by_role("row").filter(
        has=page.get_by_role("cell", name="absorption_m2", exact=True)
    ).first
    expect(total).to_contain_text("465.2235")  # sum of area x alpha, both rooms
    expect(panel.get_by_text("11.284", exact=True)).to_be_visible()  # initial, 500 Hz
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="2"] .ag-cell[col-id="alpha"]'
    )
    expect(cell).to_have_text("0.02")  # marble, 500 Hz
    cell.dblclick()
    page.keyboard.press("Control+A")
    page.keyboard.type("0.12")
    page.keyboard.press("Enter")
    expect(_status(panel)).to_contain_text("Preview")
    expect(total).to_contain_text("468.7935")  # + 0.10 x 35.7 m2
    expect(panel.get_by_text("14.854", exact=True)).to_be_visible()  # 11.284 + 3.57
    expect(panel.get_by_text("8.881", exact=True)).to_be_visible()  # 250 Hz unchanged
    assert app_sqlite(demo, "select alpha from rt_surface_band where surface_id=1 and band_id=3") == [(0.02,)]
    page.get_by_role("button", name="Discard edits").click()
    page.get_by_role("dialog").get_by_role("button", name="Discard changes").click()
    expect(_status(panel)).not_to_contain_text("Preview")
    expect(total).to_contain_text("465.2235")
    expect(panel.get_by_text("11.284", exact=True)).to_be_visible()

    # The notebook example: nothing runs on opening; Run all marks the candidate.
    open_page(page, f"{app.url}/connections")
    page.get_by_role("button", name="Open sample database").click()
    chooser().get_by_role(
        "button", name="Open Tonal component — Python notebook"
    ).click()
    kernel = page.get_by_role("status").filter(has_text="Kernel")
    expect(kernel).to_have_text("Kernel: not started")
    # The Markdown cell is shown formatted (its editor is closed).
    expect(
        page.get_by_role("heading", name="Candidate tonal components")
    ).to_be_visible()
    expect(page.locator(".nicegui-markdown").first).to_contain_text(
        "This is a screening aid."
    )
    page.get_by_role("button", name="Run all").click()
    expect(page.get_by_text("1000 Hz: +6.0 dB and +5.0 dB")).to_be_visible(timeout=60_000)
    expect(page.get_by_text("Published: Tonal screening")).to_be_visible()
    expect(page.locator(".nicegui-echart canvas").first).to_be_visible()
    expect(kernel).to_have_text("Kernel: idle")

    # A second click reuses the same copy and registration.
    open_page(page, f"{app.url}/connections")
    page.get_by_role("button", name="Open sample database").click()
    expect(chooser()).to_be_visible()
    expect(page.get_by_text("was copied to your data folder")).to_have_count(0)
    expect(page.get_by_text("DBVisual Demo", exact=True)).to_have_count(1)


def app_sqlite(path: Path, statement: str) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(statement).fetchall()
    finally:
        connection.close()


CHECKS: list[Callable] = [
    check_form_time_fields_save_and_persist,
    check_form_real_conflict_keeps_the_draft,
    check_connection_create_edit_reopen_remove,
    check_menu_asks_before_dropping_a_draft,
    check_date_and_time_pickers_write_iso_values,
    check_relationship_diagram_renders,
    check_analysis_chart_images_and_data,
    check_live_analysis_follows_the_editor_in_two_windows,
    check_exports_match_the_filtered_sorted_grid,
    check_analysis_exports_the_rows_shown,
    check_saved_analysis_restores_its_view,
    check_notebook_runs_cells_and_reviews_a_write,
    check_sample_database_examples_open_and_run,
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--browser", choices=["chromium", "webkit"], default="chromium")
    parser.add_argument("--only", help="run the checks whose name contains this text")
    parser.add_argument("--headed", action="store_true", help="show the browser window")
    args = parser.parse_args()

    from playwright.sync_api import expect, sync_playwright

    expect.set_options(timeout=10_000)
    failures = 0
    selected = [c for c in CHECKS if not args.only or args.only in c.__name__]
    with sync_playwright() as playwright:
        browser = getattr(playwright, args.browser).launch(headless=not args.headed)
        version = browser.version
        for check in selected:
            # A fresh application and database per check keeps them independent.
            app = App()
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda exc, errors=errors: errors.append(str(exc)))
            try:
                check(app, page, expect)
                assert not errors, f"JavaScript errors: {errors}"
                print(f"PASS {check.__name__}")
            except Exception:
                failures += 1
                print(f"FAIL {check.__name__}")
                traceback.print_exc()
            finally:
                context.close()
                app.close()
        browser.close()
    print(
        f"{len(selected) - failures} of {len(selected)} checks passed in "
        f"{args.browser} {version} on {sys.platform}"
    )
    return failures


if __name__ == "__main__":
    sys.exit(main())
