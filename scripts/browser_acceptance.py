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
    "connection": cid,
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
from dbvisual.core.queryspec import Filter, Param
readings = build_queryspec(md, "reading", ["station", "level", "taken"], [])
readings.params.append(Param(name="first_id", type="integer", label="First id", default=1))
readings.filters.append(
    Filter(column=next(c for c in readings.columns if c.name == "id"), op="ge", param="first_id")
)
ids["readings"] = save("sheet", "Readings", SheetSpec(connection_id=cid, spec=readings))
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
create table reading(id integer primary key, station text not null,
    level numeric(8,2) not null, taken date not null);
with recursive n(i) as (select 1 union all select i + 1 from n where i < 120)
insert into reading
select i, case i % 3 when 0 then 'north' when 1 then 'south' else 'east' end,
       (i * 7) % 50 + 0.5, date('2026-01-01', '+' || i || ' day')
from n;
""".replace("=1+1", "4000.00")


def reading(number: int) -> tuple[str, float]:
    """Station and level of reading ``number``, by the rule of the schema above."""
    return ("north", "south", "east")[number % 3], (number * 7) % 50 + 0.5


class App:
    """The application under test plus direct access to its sample database."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(
            prefix="dbvisual-acceptance-", ignore_cleanup_errors=True
        )
        root = Path(self._tmp.name).resolve()  # long path names, as the app shows
        self.data_dir = root / "userdata"
        self.data_dir.mkdir()
        # Browser checks address English accessible names, independently of the desktop locale.
        (self.data_dir / "settings.json").write_text('{"language":"en"}', encoding="utf-8")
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
        self._stderr = root / "server.log"
        self._stderr_stream = self._stderr.open("w", encoding="utf-8")
        self._process = subprocess.Popen(
            [sys.executable, "-c", _LAUNCHER, str(self.data_dir), str(port)],
            cwd=REPO,
            env=dict(os.environ, DBVISUAL_NO_BROWSER="1"),  # do not open the user's browser
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_stream,
            text=True,
        )
        deadline = time.monotonic() + 60
        while True:
            try:
                urllib.request.urlopen(self.url + "/connections", timeout=10).close()
                break
            except OSError:
                if self._process.poll() is not None or time.monotonic() > deadline:
                    self._process.terminate()
                    self._process.wait(10)
                    raise RuntimeError(
                        "The application did not start:\n"
                        + self._stderr.read_text(encoding="utf-8")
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
        self._stderr_stream.close()
        self._tmp.cleanup()

    def restart(self, mode="web") -> None:
        """Restart against the same user directory and database, preserving settings."""
        self._process.terminate()
        self._process.wait(10)
        launcher = _LAUNCHER.replace('run(mode="web",', f'run(mode="{mode}",')
        self._process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                launcher,
                str(self.data_dir),
                self.url.rsplit(":", 1)[1],
            ],
            cwd=REPO,
            env=dict(os.environ, DBVISUAL_NO_BROWSER="1"),
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_stream,
            text=True,
        )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(self.url + "/connections", timeout=10).close()
                return
            except OSError:
                if self._process.poll() is not None:
                    raise RuntimeError(self._stderr.read_text(encoding="utf-8"))
                time.sleep(0.2)
        raise RuntimeError("Restart did not complete")


def _prepare_panel(panel):
    """Reveal the explicit controls used by the detailed acceptance scenarios."""
    for caption in ("Analysis settings", "Chart settings"):
        control = panel.get_by_text(caption, exact=True)
        control.wait_for(state="visible")
        if not control.evaluate(
            "el=>el.closest('.q-expansion-item').classList.contains('q-expansion-item--expanded')"
        ):
            control.click()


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


def active_document(page, route=""):
    """Resolve the selected tab after the shell has mounted its document."""
    iframe = page.locator(
        "iframe.dbv-frame:visible" + (f'[src*="{route}"]' if route else "")
    )
    iframe.wait_for(state="visible")
    document = iframe.element_handle().content_frame()
    document.wait_for_function("() => window.socket?.connected")
    document.wait_for_timeout(350)
    return document


def home_menu(page, title, action):
    page.locator(".dbv-home-row").filter(has=page.get_by_text(title, exact=True)).click(
        button="right"
    )
    page.locator(".q-menu").get_by_text(action, exact=True).click()


def _save_form(page, expect) -> None:
    # A previous success notification can still be visible on the next record.
    expect(page.get_by_text("Changes saved.", exact=True)).to_have_count(0)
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
    stored = app.sql(
        "select name, shift, updated from employee where id in (2,3,4) order by id"
    )
    assert stored == [
        ("Bob Jr", "09:00:00.250", "2024-02-03 04:05:06.250"),
        ("Cid Jr", None, None),
        ("Dee Jr", "10:15", "2024-04-05T06:07:08"),
    ], stored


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

    # An equivalent file profile needs a separate explicit decision.
    page.get_by_role("button", name="New connection").click()
    editor = page.get_by_role("dialog").filter(has=page.get_by_label("Connection name"))
    editor.get_by_label("Database file", exact=True).fill(str(second))
    editor.get_by_label("Connection name").fill("Invoices")
    editor.get_by_role("button", name="Save", exact=True).click()
    duplicate = page.get_by_role("dialog").filter(
        has_text="An equivalent connection already exists."
    )
    expect(
        duplicate.get_by_role("button", name="Create separate connection")
    ).to_be_visible()
    duplicate.get_by_role("button", name="Cancel").click()
    expect(editor.get_by_label("Connection name")).to_have_value("Invoices")
    editor.get_by_role("button", name="Cancel").click()

    # Edit: rename, save, reload the page and browse the schema.
    home_menu(page, "Invoices", "Edit connection")
    editor = page.get_by_role("dialog").filter(has=page.get_by_label("Connection name"))
    expect(editor.get_by_label("Database file", exact=True)).to_have_value(str(second))
    editor.get_by_label("Connection name").fill("Invoices 2026")
    editor.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_be_visible()
    open_page(page, f"{app.url}/connections")
    page.locator(".dbv-home-row").filter(has_text="Invoices 2026").dblclick()
    schema = active_document(page, "/schema")
    schema.get_by_role("button", name="Structure", exact=True).click()
    expect(schema.get_by_text("invoice", exact=True)).to_be_visible()
    page.locator(".dbv-selector").click()
    page.locator(".q-menu").get_by_text("Close database", exact=True).click()
    expect(
        page.locator(".dbv-home-row").filter(has_text="Invoices 2026")
    ).to_be_visible()

    # Remove: cancel keeps it, confirm removes it; the database file stays.
    home_menu(page, "Invoices 2026", "Remove saved connection")
    confirm = page.get_by_role("dialog").filter(has_text="Remove saved connection")
    confirm.get_by_role("button", name="Cancel").click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_be_visible()
    home_menu(page, "Invoices 2026", "Remove saved connection")
    confirm = page.get_by_role("dialog").filter(has_text="Remove saved connection")
    confirm.get_by_role("button", name="Remove saved connection").click()
    expect(page.get_by_text("Invoices 2026", exact=True)).to_have_count(0)
    assert second.exists()


def check_menu_asks_before_dropping_a_draft(app: App, page, expect) -> None:
    """Navigation keeps the draft alive. Closing its tab requires a decision."""
    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    expect(page.get_by_text("Record 1 of 6")).to_be_visible()
    page.get_by_label("name", exact=True).fill("Ann (draft)")
    form_tab = page.locator(".dbv-tab").filter(has_text="Staff form")
    page.locator("[data-testid=workspace-home]").click()
    active_document(page, "/connections")
    form_tab.locator("button").first.click()
    expect(form_tab).to_have_class(re.compile(".*dbv-selected.*"))
    expect(page.get_by_label("name", exact=True)).to_have_value("Ann (draft)")
    form_tab.locator("button").last.click()
    question = page.get_by_role("dialog").filter(has_text="Discard unsaved changes?")
    expect(question).to_be_visible()
    question.get_by_role("button", name="Cancel").click()
    expect(question).to_have_count(0)
    expect(page.get_by_label("name", exact=True)).to_have_value("Ann (draft)")

    # The way back is above the name, at the top left, not among the actions.
    back = page.get_by_role("button", name="Back to Forms")
    title = page.get_by_text("Staff form", exact=True)
    assert back.bounding_box()["y"] < title.bounding_box()["y"]
    assert back.bounding_box()["x"] <= title.bounding_box()["x"] + 2
    assert (
        back.bounding_box()["y"]
        < page.get_by_role("button", name="Save", exact=True).bounding_box()["y"]
    )
    back.click()
    active_document(page, "/forms")
    form_tab.locator("button").first.click()
    expect(form_tab).to_have_class(re.compile(".*dbv-selected.*"))
    expect(page.get_by_label("name", exact=True)).to_have_value("Ann (draft)")
    form_tab.locator("button").last.click()
    expect(question).to_be_visible()
    question.get_by_role("button", name="Discard changes").click()
    expect(form_tab).to_have_count(0)
    assert app.sql("select name from employee where id = 1") == [("Ann",)]

    open_page(page, f"{app.url}/forms/{app.ids['form']}")
    form_tab.locator("button").last.click()
    expect(form_tab).to_have_count(0)
    expect(question).to_have_count(0)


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
    # The popup closes with a transition: wait until it is gone, or the next
    # calendar would be on the page together with this one.
    expect(page.locator(".q-date")).to_have_count(0)

    # DATETIME: the date popup changes the day and keeps the time of day.
    field("updated").get_by_text("event", exact=True).click()
    page.locator(".q-date__calendar-item").get_by_text("20", exact=True).click()
    expect(page.get_by_label("updated", exact=True)).to_have_value(
        "2024-01-20T03:04:05"
    )
    page.keyboard.press("Escape")
    expect(page.locator(".q-date")).to_have_count(0)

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


def check_database_page_names_closes_and_switches_the_database(
    app: App, page, expect
) -> None:
    """The open database is named; Close releases it; another can be opened."""
    second = app.data_dir.parent / "second.db"
    con = sqlite3.connect(second)
    con.execute("create table only_here(id integer primary key)")
    con.commit()
    con.close()

    open_page(page, f"{app.url}/connections")
    home = page.locator(".dbv-home-row")
    home.filter(has=page.get_by_text("shop", exact=True)).press("Enter")
    selector = page.locator(".dbv-selector")
    expect(selector).to_contain_text("shop")
    data = active_document(page, "/schema")
    expect(data.get_by_text("employee", exact=True)).to_be_visible()
    selector.click()
    page.locator(".q-menu").get_by_text("Close database", exact=True).click()
    expect(selector).to_contain_text("Open database")
    expect(page.locator('iframe.dbv-frame[src*="/schema"]')).to_have_count(0)
    moved = app.database.with_name("shop-moved.db")
    app.database.rename(moved)
    moved.rename(app.database)
    selector.click()
    page.locator(".q-menu").get_by_text("Open another database", exact=True).click()
    dialog = page.get_by_role("dialog").filter(
        has=page.get_by_label("Database file path")
    )
    dialog.get_by_label("Database file path").fill(str(second))
    dialog.get_by_role("button", name="Open", exact=True).click()
    expect(selector).to_contain_text("second.db")
    other = active_document(page, "/schema")
    expect(other.get_by_text("only_here", exact=True)).to_be_visible()
    selector.click()
    page.locator(".q-menu").get_by_text("shop", exact=True).click()
    expect(selector).to_contain_text("shop")
    data = active_document(page, "/schema")
    expect(data.get_by_text("employee", exact=True)).to_be_visible()
    expect(data.get_by_text("only_here", exact=True)).to_have_count(0)
    expect(page.locator('iframe.dbv-frame[src*="/schema"]')).to_have_count(2)
    assert second.is_file()


_ITALIAN_CSV = (
    "item_code;description;price;order_day;order_time\n"
    '00123;"Screw; flat head";12,50;03/04/2026;13:30\n'
    "00124;Nut;0,05;31/12/2026;08:05:09\n"
)


def check_csv_import_with_file_formats_and_a_checked_key(
    app: App, page, expect
) -> None:
    """Check decimal commas, ambiguous dates and proposed keys in the CSV preview."""

    def upload(name: str, text: str):
        page.get_by_role("button", name="Import CSV").click()
        dialog = page.get_by_role("dialog").filter(has_text="How the file is written")
        dialog.locator('input[type="file"]').set_input_files(
            {"name": name, "mimeType": "text/csv", "buffer": text.encode("utf-8")}
        )
        return dialog

    def chosen(dialog, label: str):
        return (
            dialog.locator(".q-field")
            .filter(has=page.get_by_label(label, exact=True))
            .locator(".q-field__native span")
        )

    def row(dialog, column: str):
        return dialog.get_by_role("row").filter(
            has=page.get_by_role("cell", name=column, exact=True)
        )

    open_page(page, f"{app.url}/schema?connection_id={app.ids['connection']}")
    expect(
        page.locator(".dbv-relation").get_by_text("employee", exact=True)
    ).to_be_visible()

    # A semicolon file: the delimiter and the decimal comma are proposed.
    dialog = upload("stock_items.csv", _ITALIAN_CSV)
    expect(chosen(dialog, "Column delimiter")).to_have_text("Semicolon (;)")
    expect(chosen(dialog, "Decimal separator")).to_have_text("Comma (12,50)")
    expect(row(dialog, "price")).to_contain_text("Decimal number")
    expect(row(dialog, "price")).to_contain_text("12.50 | 0.05")
    expect(row(dialog, "item_code")).to_contain_text("Text")
    expect(row(dialog, "item_code")).to_contain_text("00123 | 00124")
    expect(row(dialog, "order_time")).to_contain_text("13:30:00 | 08:05:09")
    # Dates are not guessed: until the order is chosen the column is text.
    expect(row(dialog, "order_day")).to_contain_text("Text")
    _choose(page, dialog, "Dates", "Day/month/year (31/12/2026)")
    expect(row(dialog, "order_day")).to_contain_text("Date")
    expect(row(dialog, "order_day")).to_contain_text("2026-04-03 | 2026-12-31")
    # The other order cannot read 31/12: the preview goes back to text.
    _choose(page, dialog, "Dates", "Month/day/year (12/31/2026)")
    expect(row(dialog, "order_day")).to_contain_text("Text")
    _choose(page, dialog, "Dates", "Day/month/year (31/12/2026)")
    expect(row(dialog, "order_day")).to_contain_text("2026-04-03 | 2026-12-31")

    dialog.get_by_label("New table name", exact=True).fill("stock_items")
    expect(chosen(dialog, "Primary key")).to_have_text("item_code")
    dialog.get_by_role("button", name="Review DDL").click()
    review = page.get_by_role("dialog").filter(has_text="Review and execute")
    expect(review).to_contain_text("NUMERIC(4, 2)")
    review.get_by_role("button", name="Execute").click()
    expect(page.get_by_text("Table stock_items created and loaded.")).to_be_visible()
    assert app.sql(
        "select item_code, description, price, order_day, order_time from stock_items order by item_code"
    ) == [
        ("00123", "Screw; flat head", 12.5, "2026-04-03", "13:30:00.000000"),
        ("00124", "Nut", 0.05, "2026-12-31", "08:05:09.000000"),
    ]

    # The next import starts from the application's own format again.
    dialog = upload("contacts.csv", "id,contact_name\n1,A\n 1,B\n")
    expect(chosen(dialog, "Column delimiter")).to_have_text("Comma (,)")
    expect(chosen(dialog, "Dates")).to_have_text("Year-month-day (2026-12-31)")
    # ``1`` and `` 1`` are the same integer: id is not offered as the key.
    expect(row(dialog, "id")).to_contain_text("Whole number")
    expect(chosen(dialog, "Primary key")).to_have_text("contact_name")
    dialog.get_by_label("Primary key", exact=True).click()
    expect(page.get_by_role("option", name="contact_name", exact=True)).to_be_visible()
    expect(page.get_by_role("option", name="id", exact=True)).to_have_count(0)
    page.get_by_role("option", name="No key (browse only)").click()
    dialog.get_by_label("New table name", exact=True).fill("contacts")
    dialog.get_by_role("button", name="Review DDL").click()
    page.get_by_role("dialog").filter(has_text="Review and execute").get_by_role(
        "button", name="Execute"
    ).click()
    expect(page.get_by_text("Table contacts created and loaded.")).to_be_visible()
    assert app.sql("select id, contact_name from contacts order by contact_name") == [(1, "A"), (1, "B")]

    # Export in the Italian format gives back the file's own spelling.
    articles = page.locator(".q-expansion-item").filter(
        has=page.get_by_text("stock_items", exact=True)
    ).last
    export_csv = articles.get_by_role("button", name="Export CSV", exact=True)
    if not export_csv.is_visible():
        articles.get_by_text("stock_items", exact=True).first.click()
    expect(export_csv).to_be_visible()
    export_csv.click()
    export = page.get_by_role("dialog").filter(has_text="Export stock_items")
    _choose(page, export, "Column delimiter", "Semicolon (;)")
    _choose(page, export, "Decimal separator", "Comma (12,50)")
    _choose(page, export, "Dates", "Day/month/year (31/12/2026)")
    with page.expect_download() as started:
        export.get_by_role("button", name="Export", exact=True).click()
    lines = Path(started.value.path()).read_text(encoding="utf-8").splitlines()
    assert lines == [
        "item_code;description;price;order_day;order_time",
        '00123;"Screw; flat head";12,50;03/04/2026;13:30:00',
        "00124;Nut;0,05;31/12/2026;08:05:09",
    ], lines
    app.sql("drop table stock_items")
    app.sql("drop table contacts")


def check_relationship_diagram_renders(app: App, page, expect) -> None:
    """The Mermaid diagram draws the foreign key between the sample tables."""
    app.sql(
        'create table "order lines" (id integer primary key, '
        "employee_id integer references employee(id))"
    )
    open_page(page, f"{app.url}/schema?connection_id={app.ids['connection']}")
    expect(
        page.locator(".dbv-relation").get_by_text("employee", exact=True)
    ).to_be_visible()
    page.get_by_role("button", name="Relationships", exact=True).click()
    diagram = page.locator(".dbv-page").filter(has_text="Relationship diagram")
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
    _prepare_panel(panel)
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
    rows = list(
        csv.reader(download("Chart data (CSV)").decode("utf-8-sig").splitlines())
    )
    assert rows[0][:3] == ["series", "x", "y"] and len(rows) > 1, rows[:2]

    # Sharing uses the application's exports, which freeze essential context.
    assert b"Staff report" in svg and b"contribute" in svg
    evidence = Path(tempfile.gettempdir()) / "dbvisual-evidence"
    evidence.mkdir(exist_ok=True)
    (evidence / "chart-with-context.png").write_bytes(png)
    (evidence / "chart-with-context.svg").write_bytes(svg)


def _status(scope) -> object:
    return scope.get_by_role("status").filter(has_text=re.compile("rows"))


def check_live_analysis_follows_the_editor_in_two_windows(
    app: App, page, expect
) -> None:
    """LA-01/02/03: draft preview, discard, grid filter, external change, closed editor."""
    open_page(page, f"{app.url}/sheets/{app.ids['sheet']}")
    expect(page.get_by_text("Page 1 · 6 rows")).to_be_visible()
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    panel.get_by_label("Reread every (s)").fill("1")
    panel.get_by_label("Reread every (s)").press("Tab")

    # A second window: a different browser page on the same live analysis.
    with page.context.expect_page() as opened:
        panel.get_by_role("button", name="Open in another window").click()
    other = opened.value
    other.wait_for_function(
        "() => window.socket !== undefined && window.socket.connected"
    )
    expect(other.get_by_text("Live analysis of this sheet")).to_be_visible()
    expect(_status(other)).to_contain_text("All filtered rows · 6 rows")
    panel.get_by_role("tab", name="Statistics").click()
    other.get_by_role("tab", name="Statistics").click()
    salary = lambda scope: (
        scope.get_by_role("row")
        .filter(  # noqa: E731
            has=scope.get_by_role("cell", name="salary", exact=True)
        )
        .first
    )

    expect(salary(other)).to_contain_text("11,251.6")  # sum of the six salaries

    # Edit a cell without saving: both views show the draft and say Preview.
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="salary"]'
    )
    cell.dblclick()
    page.keyboard.press("ControlOrMeta+A")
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
    expect(other.get_by_text(re.compile(r"Reread at \d\d:\d\d:\d\d"))).to_have_count(1)

    # Closing the panel keeps the editor as it was; the other window stays live.
    panel.get_by_role("button", name="Back to data").click(
        force=True
    ) if panel.get_by_role("button", name="Back to data").is_visible() else None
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
        # A download can finish while the previous format menu is closing.
        return _export(app, page, item)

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
    _prepare_panel(panel)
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
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="salary"]'
    )
    cell.dblclick()
    page.keyboard.press("ControlOrMeta+A")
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
    _prepare_panel(panel)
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

    # The list shows the notebook; opening it starts no kernel and runs nothing.
    open_page(page, f"{app.url}/notebooks")
    page.get_by_role("button", name="Open notebook Pay check").click()
    shell = page
    page = active_document(shell, "/notebooks/")
    kernel = page.get_by_role("status").filter(has_text="Kernel")
    expect(kernel).to_have_text("Kernel: not started")
    expect(page.get_by_text("(read when a cell asks)")).to_be_visible()
    cells = page.locator(".nicegui-codemirror")
    expect(cells).to_have_count(3)
    page.wait_for_timeout(1500)
    expect(kernel).to_have_text("Kernel: not started")

    # Type into the first cell and run it from the keyboard.
    cells.nth(0).locator(".cm-content").click()
    shell.keyboard.type("kept = 6 * 7; print('answer', kept)")
    shell.keyboard.press("Shift+Enter")
    expect(page.get_by_text("answer 42")).to_be_visible(timeout=30_000)
    expect(kernel).to_have_text("Kernel: idle")
    expect(page.get_by_text("[1]", exact=True)).to_be_visible()

    # Keep the existing editor and its selection across structural changes.
    expect(cells.nth(1).locator(".cm-content")).to_be_focused()
    first = cells.nth(0).locator(".cm-content")
    first.click()
    marker = first.element_handle()
    shell.keyboard.press("Control+Enter")
    expect(page.get_by_text("[2]", exact=True)).to_be_visible(timeout=30_000)
    expect(first).to_be_focused()
    expect(kernel).to_have_text("Kernel: idle")
    # Command on macOS, Control elsewhere. Each press must run exactly once.
    shell.keyboard.press("ControlOrMeta+Enter")
    expect(page.get_by_text("[3]", exact=True)).to_be_visible(timeout=30_000)
    expect(first).to_be_focused()
    expect(kernel).to_have_text("Kernel: idle")
    shell.keyboard.press("Alt+Enter")
    expect(cells).to_have_count(4)
    expect(cells.nth(1).locator(".cm-content")).to_be_focused()
    shell.keyboard.type("dbv.fie")
    shell.keyboard.press("Control+Space")
    expect(cells.nth(1)).to_contain_text("dbv.fields()")
    undo = page.get_by_role("button", name="Undo structure change")
    undo.click()
    expect(cells).to_have_count(3)
    page.get_by_role("button", name="Redo structure change").click()
    expect(cells).to_have_count(4)
    expect(cells.nth(1)).to_contain_text("dbv.fields()")
    undo.click()
    expect(cells).to_have_count(3)
    assert marker and marker.evaluate("el => el.isConnected")
    expect(kernel).to_have_text("Kernel: idle")

    # A long cell: busy, text shown while it runs, Interrupt stops it.
    cells.nth(1).locator(".cm-content").click()
    shell.keyboard.press("Shift+Enter")
    expect(page.get_by_text("sleeping")).to_be_visible()
    expect(kernel).to_have_text("Kernel: busy")
    expect(page.get_by_text("[*]", exact=True)).to_be_visible()
    page.get_by_role("button", name="Interrupt").click()
    expect(
        page.get_by_role("alert").filter(has_text="KeyboardInterrupt")
    ).to_be_visible()
    expect(kernel).to_have_text("Kernel: idle")

    # The page stayed usable meanwhile, and variables survived the interrupt.
    cells.nth(0).locator(".cm-content").click()
    shell.keyboard.press("ControlOrMeta+A")
    shell.keyboard.type("print('still', kept)")
    shell.keyboard.press("Shift+Enter")
    expect(page.get_by_text("still 42")).to_be_visible()

    # Restart: a clean kernel, the variable is gone.
    page.get_by_role("button", name="Restart kernel").click()
    page.get_by_role("dialog").get_by_role("button", name="Restart kernel").click()
    expect(page.get_by_text("Kernel restarted.")).to_be_visible(timeout=30_000)
    expect(kernel).to_have_text("Kernel: idle")
    cells.nth(0).locator(".cm-content").click()
    shell.keyboard.press("Shift+Enter")
    expect(page.get_by_role("alert").filter(has_text="NameError")).to_be_visible()

    # The data cell: reads the report, publishes a chart, proposes a write.
    cells.nth(2).locator(".cm-content").click()
    shell.keyboard.press("Shift+Enter")
    expect(page.get_by_text("rows: 6")).to_be_visible()
    expect(page.get_by_text("Published: Pay by person")).to_be_visible()
    expect(page.locator(".nicegui-echart canvas").first).to_be_visible()
    expect(page.get_by_text("All filtered rows · 6 rows", exact=True)).to_be_visible()
    review = page.locator(".q-card").filter(has_text="Review write to “department”")
    expect(review).to_contain_text("1 row to add, 1 row to change, 0 already stored")
    expect(review.get_by_role("cell", name="Support", exact=True)).to_be_visible()
    expect(review.get_by_role("cell", name="Helpdesk", exact=True)).to_be_visible()
    assert app.sql("select name from department where id >= 3") == [("Support",)]
    review.get_by_role("button", name="Write to database").click()
    expect(
        page.get_by_text("Written to “department”: 1 added, 1 changed.")
    ).to_be_visible()
    assert app.sql("select id, name from department where id >= 3 order by id") == [
        (3, "Helpdesk"),
        (4, "Lab"),
    ]
    expect(review).to_have_count(0)

    # Save, export and reopen: outputs are there, nothing runs by itself.
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Notebook saved.")).to_be_visible()
    with shell.expect_download() as started:
        page.get_by_role("button", name="Export (.ipynb)").click()
    exported = json.loads(Path(started.value.path()).read_text(encoding="utf-8"))
    assert exported["nbformat"] == 4 and len(exported["cells"]) == 3
    assert exported["cells"][2]["execution_count"] == 2, exported["cells"][2]
    assert "print('still', kept)" in "".join(exported["cells"][0]["source"])

    page = shell
    open_page(page, f"{app.url}/notebooks/Pay%20check")
    kernel = page.get_by_role("status").filter(has_text="Kernel")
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
    expect(
        page.get_by_text("Imported as “Pay check 2”. No cell was run.")
    ).to_be_visible()
    expect(page.get_by_role("button", name="Open notebook Pay check 2")).to_be_visible()

    # Opening a long document creates the remaining editors incrementally.
    _notebook_file(app, "Many cells", report, *(f"n = {i}" for i in range(50)))
    open_page(page, f"{app.url}/notebooks/Many%20cells")
    editors = page.locator(".cm-content")
    expect(editors).to_have_count(50, timeout=30_000)
    expect(editors.last).to_contain_text("n = 49")
    expect(page.get_by_text("Kernel: not started", exact=True)).to_be_visible()
    saved_editor = editors.last.element_handle()
    editors.last.click()
    page.get_by_role("button", name="Move cell up", exact=True).click()
    expect(editors.nth(48)).to_contain_text("n = 49")
    assert saved_editor and saved_editor.evaluate("el => el.isConnected")


def check_sample_database_examples_open_and_run(app: App, page, expect) -> None:
    """LA-11/LA-14: one click sets up the sample database; its examples work."""
    demo = app.data_dir / "demo" / "DBVisual_Demo.sqlite"
    assert not demo.exists()

    def chooser():
        return page.get_by_role("dialog").filter(has_text="Sample database")

    open_page(page, f"{app.url}/connections")
    navigation = page.get_by_role("navigation", name="Main navigation")
    expect(navigation.get_by_text("Sample database")).to_have_count(0)
    _sample_database(page)
    expect(page.get_by_text("was copied to your data folder")).to_be_visible(
        timeout=30_000
    )
    expect(chooser()).to_be_visible()
    assert demo.is_file()
    for title in (
        "Measured T20",
        "Room treatment — SQLite formulas",
        "Optical filters and calibration",
        "Sales, costs and margins",
        "Purchases by supplier area",
        "Discount impact — Python notebook",
        "Tonal component detection",
    ):
        expect(chooser().get_by_text(title, exact=True)).to_be_visible()
    expect(chooser().get_by_text("Synthetic data")).to_have_count(5)
    expect(chooser().get_by_text("From the supplied workbook")).to_have_count(2)
    chooser().get_by_test_id("demo-acustica").click()
    catalog = active_document(page, "/demo/acustica")
    expect(catalog.locator("[data-acustica]")).to_have_count(10)
    catalog.locator('[data-acustica="massa"]').click()
    acoustic = active_document(page, "/demo/workbooks/massa")
    expect(acoustic.locator(".ac-results").first).to_be_visible(timeout=30_000)
    acoustic.get_by_role("tab").nth(1).click()
    expect(acoustic.locator(".ac-source-cell")).to_contain_text("=C4*B4")
    open_page(page, f"{app.url}/connections")
    _sample_database(page)
    expect(chooser()).to_be_visible()

    # Room treatment: the report opens on its saved analysis, formulas included.
    chooser().get_by_role(
        "button", name="Open analysis: Room treatment — SQLite formulas"
    ).click()
    doc = active_document(page, "/reports/")
    panel = doc.locator(".dbv-analysis")
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text(
        "All filtered rows · 12 rows", timeout=30_000
    )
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
        doc.get_by_role("button", name="Export rows").click()
        doc.get_by_role("button", name="Rows (CSV)").click()
    rows = list(csv.DictReader(Path(started.value.path()).open(encoding="utf-8-sig")))
    row = next(
        r for r in rows if r["scenario"] == "initial" and float(r["centre_hz"]) == 500
    )
    assert f"{float(row['t60_s']):.6g}" == "1.38966", row
    treated = next(
        r for r in rows if r["scenario"] == "treated" and float(r["centre_hz"]) == 500
    )
    assert f"{float(treated['t60_s']):.6g}" == "0.502595", treated

    # Show data: the editable surfaces. An unsaved coefficient moves the chart.
    open_page(page, f"{app.url}/connections")
    _sample_database(page)
    expect(chooser()).to_be_visible()
    chooser().get_by_role(
        "button", name="Open data: Room treatment — SQLite formulas"
    ).click()
    doc = active_document(page, "/sheets/")
    expect(doc.get_by_text("Page 1 ·")).to_be_visible(timeout=30_000)
    doc.locator(".q-btn-dropdown__arrow-container").first.click()
    doc.get_by_role("button", name="Fixed absorption by band", exact=True).click()
    panel = doc.locator(".dbv-analysis")
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text("All filtered rows · 186 rows")
    panel.get_by_role("tab", name="Statistics").click()
    total = (
        panel.get_by_role("row")
        .filter(has=doc.get_by_role("cell", name="absorption_m2", exact=True))
        .first
    )
    expect(total).to_contain_text("465.2235")  # sum of area x alpha, both rooms
    expect(panel.get_by_text("11.284", exact=True)).to_be_visible()  # initial, 500 Hz
    cell = doc.locator(
        '.ag-center-cols-container .ag-row[row-index="2"] .ag-cell[col-id="alpha"]'
    )
    expect(cell).to_have_text("0.02")  # marble, 500 Hz
    cell.dblclick()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("0.12")
    page.keyboard.press("Enter")
    expect(_status(panel)).to_contain_text("Preview")
    expect(total).to_contain_text("468.7935")  # + 0.10 x 35.7 m2
    expect(panel.get_by_text("14.854", exact=True)).to_be_visible()  # 11.284 + 3.57
    expect(panel.get_by_text("8.881", exact=True)).to_be_visible()  # 250 Hz unchanged
    assert app_sqlite(
        demo, "select alpha from rt_surface_band where surface_id=1 and band_id=3"
    ) == [(0.02,)]
    doc.get_by_role("button", name="Discard edits").click()
    doc.get_by_role("dialog").get_by_role("button", name="Discard changes").click()
    expect(_status(panel)).not_to_contain_text("Preview")
    expect(total).to_contain_text("465.2235")
    expect(panel.get_by_text("11.284", exact=True)).to_be_visible()

    # The notebook example: nothing runs on opening; Run all marks the candidate.
    open_page(page, f"{app.url}/connections")
    _sample_database(page)
    chooser().locator('[data-workbook="tonale"]').click()
    doc = active_document(page, "/demo/workbooks")
    expect(doc.get_by_role("tab")).to_have_count(11)
    expect(doc.get_by_role("tab", name="ISO 226 2003", exact=True)).to_be_visible()
    expect(doc.locator("#edit-acoustic-formula")).to_be_visible()
    doc.get_by_role("link", name="Open notebook", exact=True).click()
    doc = active_document(page, "/notebooks/")
    kernel = doc.get_by_role("status").filter(has_text="Kernel")
    expect(kernel).to_have_text("Kernel: not started")
    doc.get_by_role("button", name="Run all").click()
    expect(doc.get_by_text("Published: Spectrum and equal-loudness contours")).to_be_visible(
        timeout=60_000
    )
    expect(doc.locator(".nicegui-echart canvas").first).to_be_visible()
    expect(kernel).to_have_text("Kernel: idle")

    # A second use reuses the same copy and registration, from any page.
    open_page(page, f"{app.url}/connections")
    page.locator(".dbv-selector").click()
    page.locator(".q-menu").get_by_text("Open another database", exact=True).click()
    page.get_by_role("dialog").get_by_text("Open demo database", exact=True).click()
    expect(chooser()).to_be_visible()
    expect(page.get_by_text("was copied to your data folder")).to_have_count(0)
    open_page(page, f"{app.url}/connections")
    expect(page.get_by_text("DBVisual Demo", exact=True)).to_have_count(1)

    # A separate tab keeps the draft alive. Closing its editor still requires a decision.
    open_page(page, f"{app.url}/sheets/{app.ids['sheet']}")
    expect(page.get_by_text("Page 1 · 6 rows.")).to_be_visible()
    cell = page.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="name"]'
    )
    cell.dblclick()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.type("Draft")
    page.keyboard.press("Enter")
    _choose_database_page(page)
    active_document(page, "/schema")
    editor = page.locator(".dbv-tab").filter(has_text="Staff sheet")
    editor.locator("button").first.click()
    expect(editor).to_have_class(re.compile(".*dbv-selected.*"))
    editor.locator("button").last.click()
    asking = page.get_by_role("dialog").filter(has_text="Discard")
    expect(asking).to_be_visible()
    asking.get_by_role("button", name="Cancel").click()
    assert "/sheets/" in page.url  # still on the sheet, the draft kept
    expect(cell).to_have_text("Draft")


def _choose_database_page(page) -> None:
    navigation = page.get_by_role("navigation", name="Main navigation")
    if not navigation.is_visible():
        page.get_by_role("button", name="Menu", exact=True).click()
    navigation.get_by_role("link", name="Database", exact=True).click()


def _sample_database(page) -> None:
    page.get_by_role("button", name="Open demo database", exact=True).click()


def app_sqlite(path: Path, statement: str) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(statement).fetchall()
    finally:
        connection.close()


_GRID_IDS = """
(arg) => {
  const wrapper = document.querySelector('.ag-root-wrapper').closest('[id^="c"]');
  const api = window.getElement(Number(wrapper.id.slice(1))).api;
  if (arg && arg.filter !== undefined) api.setFilterModel(arg.filter);
  if (arg && arg.select) api.forEachNode(n => n.setSelected(arg.select.includes(n.data.id)));
  const rows = [];
  api.forEachNodeAfterFilterAndSort(node => rows.push(node.data.id));
  return rows;
}
"""


def _choose(page, scope, label: str, option: str) -> None:
    """Pick ``option`` in the select labelled ``label`` inside ``scope``."""
    scope.get_by_label(label, exact=True).click()
    page.get_by_role("option", name=option, exact=True).click()
    expect_closed = page.get_by_role("listbox")
    expect_closed.wait_for(state="hidden")


def _export(app: App, page, item: str) -> Path:
    entry = page.get_by_role("button", name=item, exact=True)
    if not entry.is_visible():
        page.get_by_role("button", name="Export rows").click()
    with page.expect_download() as started:
        entry.click()
    target = app.data_dir / "downloads" / started.value.suggested_filename
    started.value.save_as(target)
    entry.wait_for(state="hidden")
    return target


def check_scopes_agree_in_grid_statistics_chart_notebook_and_exports(
    app: App, page, expect
) -> None:
    """LA-02: 120 rows on three pages; every consumer shows the rows of the scope."""
    from openpyxl import load_workbook

    # What the user asks for: readings from 11 on, station north, level above 20.
    matching = [
        n for n in range(11, 121) if reading(n)[0] == "north" and reading(n)[1] > 20
    ]
    on_page_two = [n for n in matching if 61 <= n <= 110]  # ids 61..110
    chosen = [n for n in on_page_two if n % 2 == 0][:3]
    assert (len(matching), len(on_page_two), chosen) == (23, 9, [78, 84, 90])

    open_page(page, f"{app.url}/sheets/{app.ids['readings']}")
    expect(page.get_by_text("Page 1 · 50 rows.")).to_be_visible()
    page.get_by_label("First id", exact=True).fill("11")  # a typed parameter
    page.get_by_role("button", name="Apply filters").click()
    expect(page.locator('.ag-row[row-index="0"] .ag-cell[col-id="id"]')).to_have_text(
        "11"
    )
    page.get_by_role("button", name="Next page").click()
    expect(page.get_by_text("Page 2 · 50 rows.")).to_be_visible()
    page.get_by_placeholder("Search...").fill("north")  # search
    level = {"level": {"filterType": "number", "type": "greaterThan", "filter": 20}}
    shown = page.evaluate(
        _GRID_IDS, {"filter": level, "select": chosen}
    )  # column filter
    assert shown == on_page_two, shown  # the grid: page 2 of the filtered query

    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    _prepare_panel(panel)
    expected = {
        "All filtered rows": (matching, f"All filtered rows · {len(matching)} rows"),
        "Current page": (
            on_page_two,
            f"Current page · {len(on_page_two)} rows of {len(matching)} matching",
        ),
        "Selected rows": (
            chosen,
            f"Selected rows · {len(chosen)} rows of {len(matching)} matching",
        ),
    }
    for scope, (ids, description) in expected.items():
        _choose(page, panel, "Rows analysed", scope)
        expect(_status(panel)).to_contain_text(description)
        total = sum(reading(n)[1] for n in ids)

        # Statistics: number of rows and the sum of the level.
        panel.get_by_role("tab", name="Statistics").click()
        row = (
            panel.get_by_role("row")
            .filter(has=page.get_by_role("cell", name="level", exact=True))
            .first
        )
        expect(row).to_contain_text(f"{total:,.4f}".rstrip("0").rstrip("."))
        cells = row.get_by_role("cell").all_inner_texts()
        assert cells[2] == cells[3] == str(len(ids)), (scope, cells)

        # Chart: one bar per station; only north is left, with the same sum.
        panel.get_by_role("tab", name="Charts").click()
        with page.expect_download() as started:
            panel.get_by_role("button", name="Chart data (CSV)").click()
        points = list(
            csv.DictReader(Path(started.value.path()).open(encoding="utf-8-sig"))
        )
        drawn = {p["x"]: (float(p["y"]), int(p["n"])) for p in points}
        assert drawn == {"north": (total, len(ids))}, (scope, points)

        # Tabular exports: the same keys in the same order.
        with _export(app, page, "Rows (CSV)").open(
            encoding="utf-8-sig", newline=""
        ) as f:
            table = list(csv.reader(f))
        assert [int(r[0]) for r in table[1:]] == ids, (scope, "csv")
        book = load_workbook(_export(app, page, "Snapshot (Excel)"))
        cells = [[c.value for c in r] for r in book["Snapshot"].iter_rows()]
        assert [r[0] for r in cells[1:]] == ids, (scope, "xlsx")
        about = {r[0].value: r[1].value for r in book["About"].iter_rows()}
        assert about["Rows"] == description and about["Search"] == "north", about
        assert about["Column filters"] == "level > 20", about
        html = _export(app, page, "Snapshot (HTML)").read_text(encoding="utf-8")
        assert [int(n) for n in re.findall(r"<tr><td>(\d+)</td>", html)] == ids

    # Notebook input: the three scopes, read through dbv from the same analysis.
    with page.context.expect_page() as opened:
        panel.get_by_role("button", name="Open in another window").click()
    other = opened.value
    other.wait_for_load_state()
    session = other.url.rsplit("/", 1)[1]
    other.close()
    _notebook_file(
        app,
        "Scopes",
        {"kind": "sheet", "definition_id": int(app.ids["readings"])},
        "for scope in ('all', 'page', 'selected'):\n"
        "    t = dbv.read(scope)\n"
        "    print(scope, t.scope, [r['id'] for r in t])\n"
        "print('default', dbv.read().scope)",
    )
    notebook = page.context.new_page()
    open_page(notebook, f"{app.url}/notebooks/Scopes?session={session}")
    expect(notebook.get_by_text("(live analysis)")).to_be_visible()
    notebook.get_by_role("button", name="Run all").click()
    expect(notebook.get_by_text("default selected")).to_be_visible(timeout=60_000)
    printed = notebook.get_by_text("default selected").inner_text()
    lines = dict(line.split(" ", 1) for line in printed.splitlines() if " " in line)
    assert lines["all"] == f"all {matching}", lines
    assert lines["page"] == f"page {on_page_two}", lines
    assert lines["selected"] == f"selected {chosen}", lines
    notebook.close()

    # Another page of the grid: the whole-result figures do not move.
    _choose(page, panel, "Rows analysed", "All filtered rows")
    page.get_by_role("button", name="Previous page").click()
    expect(page.get_by_text("Page 1 · 50 rows.")).to_be_visible()
    expect(_status(panel)).to_contain_text(f"All filtered rows · {len(matching)} rows")


def _chart_points(page, panel) -> dict[str, float]:
    with page.expect_download() as started:
        panel.get_by_role("button", name="Chart data (CSV)").click()
    rows = csv.DictReader(Path(started.value.path()).open(encoding="utf-8-sig"))
    return {row["x"]: float(row["y"]) for row in rows}


def check_live_data_through_edit_discard_save_conflict_and_outage(
    app: App, page, expect
) -> None:
    """LA-03: groups follow a draft, a discard, a save, a conflict, a failed reread."""

    def grid_cell(row: int, column: str):
        return page.locator(
            f'.ag-center-cols-container .ag-row[row-index="{row}"] .ag-cell[col-id="{column}"]'
        )

    def type_into(row: int, column: str, text: str) -> None:
        grid_cell(row, column).dblclick()
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.type(text)
        page.keyboard.press("Enter")
        # The cell shows what was typed: an edit must not look lost.
        expect(grid_cell(row, column)).to_have_text(text)

    def discard() -> None:
        page.get_by_role("button", name="Discard edits").click()
        page.get_by_role("dialog").get_by_role("button", name="Discard changes").click()

    open_page(page, f"{app.url}/sheets/{app.ids['sheet']}")
    expect(page.get_by_text("Page 1 · 6 rows.")).to_be_visible()
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    panel.get_by_label("Reread every (s)").fill("1")
    panel.get_by_label("Reread every (s)").press("Tab")
    _choose(page, panel, "X axis / category", "department_id")
    _choose(page, panel, "Value", "salary")
    saved = {"1": 4751.35, "2": 6000.25, "3": 500.0}
    assert _chart_points(page, panel) == saved

    # An unsaved edit moves Ann from department 1 to department 3.
    type_into(0, "department_id", "3")
    expect(_status(panel)).to_contain_text("Preview")
    assert _chart_points(page, panel) == {"1": 3750.85, "2": 6000.25, "3": 1500.5}
    assert app.sql("select department_id from employee where id = 1") == [(1,)]
    discard()
    expect(_status(panel)).not_to_contain_text("Preview")
    assert _chart_points(page, panel) == saved

    # A successful save: the figures stay and are no longer a preview.
    type_into(4, "salary", "600.5")
    expect(_status(panel)).to_contain_text("Preview")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Save changes").click()
    expect(_status(panel)).not_to_contain_text("Preview")
    assert app.sql("select salary from employee where id = 5") == [(600.5,)]
    saved["3"] = 600.5
    assert _chart_points(page, panel) == saved

    # A conflict: someone else moves Ann while this window has her edited.
    type_into(0, "department_id", "3")
    app.sql("update employee set department_id = 2 where id = 1")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Save changes").click()
    conflict = page.get_by_role("dialog").filter(
        has_text="Resolve changes made by another user"
    )
    expect(conflict).to_be_visible()
    conflict.get_by_role("button", name="Keep editing").click()
    assert app.sql("select department_id from employee where id = 1") == [(2,)]
    expect(_status(panel)).to_contain_text("Preview")  # the draft is still there
    assert _chart_points(page, panel)["3"] == 1601.0  # 600.5 + Ann's 1000.50
    discard()
    # After the discard the analysis shows what the other user saved.
    expect(_status(panel)).not_to_contain_text("Preview")
    moved = {"1": 3750.85, "2": 7000.75, "3": 600.5}
    assert _chart_points(page, panel) == moved

    # A save the database refuses is rolled back as a whole.
    type_into(1, "salary", "2222.25")  # valid
    type_into(2, "department_id", "99")  # no such department
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("dialog").get_by_role("button", name="Save changes").click()
    page.wait_for_timeout(1500)
    assert app.sql("select salary from employee where id = 2") == [(2000.25,)]
    assert app.sql("select department_id from employee where id = 3") == [(1,)]
    page.keyboard.press("Escape")
    expect(_status(panel)).to_contain_text("Preview")
    discard()
    expect(_status(panel)).not_to_contain_text("Preview")
    assert _chart_points(page, panel) == moved

    # The database stops answering: the last result stays, marked Stale; then
    # it answers again and the mark goes away.
    stale = panel.get_by_text("Stale", exact=True)
    expect(stale).to_be_hidden()
    app.sql("alter table employee rename to employee_away")
    expect(stale).to_be_visible(timeout=15_000)
    expect(_status(panel)).to_contain_text("could not be reread")
    assert _chart_points(page, panel) == moved  # the last good result
    app.sql("alter table employee_away rename to employee")
    expect(stale).to_be_hidden(timeout=15_000)
    expect(_status(panel)).not_to_contain_text("could not be reread")
    app.sql("update employee set department_id = 1 where id = 1")
    app.sql("update employee set salary = 500 where id = 5")


def check_layouts_keyboard_and_a_pinned_label_at_three_widths(
    app: App, page, expect
) -> None:
    """LA-01/LA-09: each layout at 360, 785 and 1366 px; toggles by keyboard; a pin."""
    url = f"{app.url}/reports/{app.ids['report']}"

    def fits(target) -> bool:
        return target.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")

    def legend_shown(target) -> bool:
        return target.evaluate(
            """() => {
              const el = document.querySelector('.nicegui-echart');
              return getElement(Number(el.id.slice(1))).chart.getOption().legend[0].show;
            }"""
        )

    for width, height in ((360, 640), (785, 548), (1366, 768)):
        page.set_viewport_size({"width": width, "height": height})
        open_page(page, url)
        expect(page.get_by_text("6 rows loaded.")).to_be_visible()
        page.get_by_role("button", name="Analyze", exact=True).click()
        panel = page.locator(".dbv-analysis")
        _prepare_panel(panel)
        expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
        chart = panel.locator(".nicegui-echart canvas").first
        expect(chart).to_be_visible()
        grid = page.locator(".dbv-data")
        back = panel.get_by_role("button", name="Back to data")
        expect(back).to_be_visible()
        if width <= 600:
            # The analysis takes the page; the data is one button away.
            expect(grid).to_be_hidden()
        else:
            expect(grid).to_be_visible()  # side by side
            assert chart.bounding_box()["x"] > grid.bounding_box()["x"]
        assert fits(page), f"horizontal scrolling at {width}px"

        # Chart elements by keyboard only: open, move to Legend, switch it off.
        assert legend_shown(page) is True
        elements = panel.get_by_role("button", name="Chart elements")
        elements.focus()
        page.keyboard.press("Enter")
        legend = page.get_by_role("switch", name="Legend")
        expect(legend).to_be_visible()
        # The opened menu takes the focus; Tab then walks through its switches.
        page.wait_for_function(
            "() => document.activeElement.getAttribute('role') === 'menu'"
        )
        for _ in range(12):
            if legend.evaluate("el => el === document.activeElement"):
                break
            page.keyboard.press("Tab")
        assert legend.evaluate("el => el === document.activeElement"), (
            "Legend not reachable"
        )
        page.keyboard.press("Space")
        expect(legend).to_have_attribute("aria-checked", "false")
        page.wait_for_function(
            """() => {
              const el = document.querySelector('.nicegui-echart');
              return getElement(Number(el.id.slice(1))).chart.getOption().legend[0].show === false;
            }"""
        )
        page.keyboard.press("Space")
        expect(legend).to_have_attribute("aria-checked", "true")
        page.keyboard.press("Escape")
        expect(legend).to_be_hidden()
        assert fits(page)

        back.click()  # closes the panel in either layout
        expect(grid).to_be_visible()
        expect(panel).to_be_hidden()

        # The separate view at the same width.
        open_page(page, url)
        page.get_by_role("button", name="Analyze", exact=True).click()
        _prepare_panel(page.locator(".dbv-analysis"))
        with page.context.expect_page() as opened:
            page.locator(".dbv-analysis").get_by_role(
                "button", name="Open in another window"
            ).click()
        other = opened.value
        other.set_viewport_size({"width": width, "height": height})
        other.wait_for_function(
            "() => window.socket !== undefined && window.socket.connected"
        )
        expect(other.get_by_text("Live analysis of this report")).to_be_visible()
        expect(other.locator(".nicegui-echart canvas").first).to_be_visible()
        assert fits(other), f"the separate view scrolls sideways at {width}px"
        other.close()

    # A pinned label: click the bar of one person, keep its label, filter the
    # person out and back in. The label belongs to the record, not the position.
    page.set_viewport_size({"width": 1366, "height": 768})
    open_page(page, url)
    page.get_by_role("button", name="Analyze", exact=True).click()
    panel = page.locator(".dbv-analysis")
    _prepare_panel(panel)
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    _choose(page, panel, "Value", "salary")
    chart = panel.locator(".nicegui-echart canvas").first
    expect(chart).to_be_visible()
    page.wait_for_function(
        """() => {
          const el = document.querySelector('.nicegui-echart');
          const series = getElement(Number(el.id.slice(1))).chart.getOption().series;
          return series.length > 0 && String(series[0].name).includes('salary');
        }"""
    )
    page.wait_for_timeout(400)  # the bars finish their animation
    spot = page.evaluate(
        """() => {
          const el = document.querySelector('.nicegui-echart');
          const chart = getElement(Number(el.id.slice(1))).chart;
          const names = chart.getOption().xAxis[0].data;
          const index = names.indexOf('Bob');
          const item = chart.getOption().series[0].data[index];
          const value = item && item.value !== undefined ? item.value : item;
          const y = Array.isArray(value) ? value[1] : value;
          return chart.convertToPixel({seriesIndex: 0}, [index, y / 2]);
        }"""
    )
    chart.click(position={"x": spot[0], "y": spot[1]})
    detail = page.get_by_role("dialog").filter(has_text="Chart value details")
    detail.get_by_role("button", name="Series settings", exact=True).click()
    dialog = page.get_by_role("dialog").last
    dialog.get_by_role("button", name="Keep a label on this point").click()
    expect(
        dialog.get_by_role("button", name="Remove the label from this point")
    ).to_be_visible()
    dialog.get_by_role("button", name="Close").click()
    detail.get_by_role("button", name="Close", exact=True).click()

    def labels() -> dict[str, str]:
        with page.expect_download() as started:
            panel.get_by_role("button", name="Chart data (CSV)").click()
        rows = csv.DictReader(Path(started.value.path()).open(encoding="utf-8-sig"))
        return {row["x"]: row["label"] for row in rows if row["label"]}

    assert list(labels()) == ["Bob"], labels()
    # Sort the grid the other way: the label stays on Bob.
    header = page.locator('.ag-header-cell[col-id="name"]')
    header.click()
    header.click()
    expect(header).to_have_attribute("aria-sort", "descending")
    assert list(labels()) == ["Bob"], labels()
    # Filter Bob out: no label is shown, and none moves to another bar.
    page.evaluate(
        _GRID_ROWS.replace(
            "ARG",
            '{"department_id": {"filterType": "number", "type": "equals", "filter": 1}}',
        )
    )
    expect(_status(panel)).to_contain_text("All filtered rows · 3 rows")
    assert labels() == {}, labels()
    # Bring him back: so is his label.
    page.evaluate(_GRID_ROWS.replace("ARG", "{}"))
    expect(_status(panel)).to_contain_text("All filtered rows · 6 rows")
    assert list(labels()) == ["Bob"], labels()


def check_access_dialogs_keep_limits_readable(app: App, page, expect) -> None:
    """Keep row limits and grant lifetimes separate from their labels."""
    page.set_viewport_size({"width": 1366, "height": 768})
    open_page(page, f"{app.url}/settings")
    for action, defaults in (("mcp-add", ["20", "24"]), ("publish", ["8"])):
        page.locator(f'[data-testid="{action}"]').click()
        dialog = page.locator(".q-dialog:visible")
        controls = dialog.locator(".q-field").filter(
            has=page.locator('input[type="number"]')
        )
        expect(controls).to_have_count(len(defaults))
        for i, value in enumerate(defaults):
            field = controls.nth(i)
            expect(field.locator("input")).to_have_value(value)
            label = field.locator(".q-field__label")
            expect(label).to_be_visible()
            assert label.evaluate(
                "el => el.offsetHeight <= Math.ceil(parseFloat(getComputedStyle(el).lineHeight))"
            ), label.inner_text()
        page.keyboard.press("Escape")
        expect(dialog).to_have_count(0)


def check_notebook_dependency_navigation_and_clear(app: App, page, expect) -> None:
    """A changed input identifies its first affected cell without running Python."""
    _notebook_file(
        app, "Optics", {"kind": "report", "definition_id": int(app.ids["report"])},
        "power = 100", "loss = 150 - power", "print('Loss',loss)",
    )
    open_page(page, app.url + "/notebooks/Optics")
    cells = page.locator(".nb-cell")
    first = cells.nth(0).locator(".cm-content")
    last = cells.nth(2)
    first.wait_for()
    page.get_by_role("button", name="Run all", exact=True).click()
    expect(last.get_by_text("Loss 50", exact=True)).to_be_visible(timeout=30000)
    first.click()
    page.keyboard.press("ControlOrMeta+A")
    page.keyboard.insert_text("power = 120")
    go = last.get_by_role("button", name="Go to cell 1", exact=True)
    expect(go).to_be_visible()
    # Allow the drawer to finish moving as the window crosses its breakpoint.
    for width in (1101, 921, 784):
        page.set_viewport_size({"width": width, "height": 561})
        page.wait_for_function("""() => {
            const buttons = Array.from(document.querySelectorAll('.nb-bar .q-btn'))
            const first = buttons[0].getBoundingClientRect()
            return buttons.every(button => button.getBoundingClientRect().top < first.bottom)
        }""")
    page.set_viewport_size({"width": 390, "height": 760})
    # The dependency action stays on one line and never obscures the status.
    assert go.evaluate("""el => {
        const label = el.querySelector('.q-btn__content span')
        return label.offsetHeight <= Math.ceil(parseFloat(getComputedStyle(label).lineHeight))
    }""")
    page.emulate_media(color_scheme="dark")
    page.wait_for_function("""() => {
        const editor = document.querySelector('.nb-cell .cm-editor')
        return document.body.classList.contains('body--dark') &&
            getComputedStyle(editor).backgroundColor !== 'rgb(255, 255, 255)'
    }""")
    expect(first).to_contain_text("120")
    go.click()
    expect(first).to_be_focused()
    expect(last.get_by_text("Loss 50", exact=True)).to_be_visible()
    page.emulate_media(color_scheme="light")
    page.set_viewport_size({"width": 1366, "height": 768})
    last.locator(".cm-content").click()
    page.get_by_role("button", name="Run through this cell", exact=True).click()
    expect(last.get_by_text("Loss 30", exact=True)).to_be_visible(timeout=30000)
    expect(go).to_have_count(0)
    clear = page.get_by_role("button", name="Clear outputs", exact=True)
    clear.click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_role("button", name="Cancel", exact=True).click()
    expect(dialog).to_have_count(0)
    expect(last.get_by_text("Loss 30", exact=True)).to_be_visible()
    clear.click()
    dialog.get_by_role("button", name="Clear outputs", exact=True).click()
    expect(last.get_by_text("Loss 30", exact=True)).to_have_count(0)
    expect(first).to_contain_text("120")


def check_grouped_percentage_in_browser_and_download(app: App, page, expect) -> None:
    """The same filtered details must feed the grouped grid and the real download."""
    code = """
import sys, platformdirs
platformdirs.user_data_dir = lambda *a, **k: sys.argv[1]
from dbvisual.app import state
from dbvisual.app.report_service import ReportSpec
s=state.init_state(use_keyring=False)
report=ReportSpec(connection_id=int(sys.argv[2]), source="custom", custom_sql=(
    "SELECT area, margin, revenue, 100.0 * margin / revenue AS pct FROM sales_margin"
))
print(s.store.create_definition_in("Default", "report", "Margin", report.to_json()))
"""
    app.sql("CREATE TABLE sales_margin(area TEXT, margin INTEGER, revenue INTEGER)")
    app.sql("INSERT INTO sales_margin VALUES ('North',10,20),('North',20,180),('South',30,100)")
    did = subprocess.check_output(
        [sys.executable, "-c", code, str(app.data_dir), app.ids["connection"]],
        text=True, cwd=REPO,
    ).strip()
    open_page(page, app.url + "/reports/" + did)
    page.get_by_text("Grouping and subtotals", exact=True).click()

    def choose(label, item):
        field = page.locator(".q-field").filter(has=page.get_by_text(label, exact=True))
        field.click()
        page.get_by_role("option", name=item, exact=True).click()
        expect(field).to_contain_text(item)
        if label == "Group by (levels)":
            page.keyboard.press("Escape")
        expect(page.get_by_role("listbox")).to_have_count(0)

    expect(page.get_by_text("3 rows loaded", exact=False)).to_be_visible()
    choose("Group by (levels)", "area")
    choose("Subtotal field", "pct")
    choose("Aggregate", "Ratio of sums (%)")
    choose("Numerator", "margin")
    choose("Denominator", "revenue")
    page.get_by_role("button", name="Apply grouping").click()
    rows = page.locator('.ag-center-cols-container .ag-row')
    expect(rows).to_have_count(8)
    expect(rows.last.locator('[col-id="pct"]')).to_have_text("20")
    with page.expect_download() as started:
        page.get_by_role("button", name="Export CSV", exact=True).click()
    with Path(started.value.path()).open(encoding="utf-8-sig") as file:
        exported = list(csv.DictReader(file))
    assert exported[-1]["pct"] == "20"
    assert exported[-1]["Count"] == "3"


def check_linked_report_observes_external_notebook_changes(app: App, page, expect) -> None:
    """An open report must notice replacement, deletion and recovery across processes."""
    _notebook_file(
        app, "Readings", {"kind": "report", "definition_id": int(app.ids["report"])},
        'dbv.publish("Measurement", [{"nm": 530, "power": 4242}])',
    )
    open_page(page, app.url + "/notebooks/Readings")
    page.get_by_role("button", name="Run all", exact=True).click()
    expect(page.get_by_text("Published: Measurement", exact=True)).to_be_visible(timeout=30000)
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Notebook saved.", exact=True)).to_be_visible()
    code = """
import sys, platformdirs
platformdirs.user_data_dir = lambda *a, **k: sys.argv[1]
from dbvisual.app import state
from dbvisual.app.notebook_store import load_notebook
from dbvisual.app.publication_ui import linked_report
from dbvisual.app.publications import reference
from dbvisual.notebook.document import PUBLISHED_MIME
s = state.init_state(use_keyring=False)
book = load_notebook("Readings")
cell = book.cells[0]
result = next(o["data"][PUBLISHED_MIME] for o in cell.outputs if PUBLISHED_MIME in o.get("data", {}))
_, report = linked_report(s, reference(book, cell, result))
print(s.store.create_definition_in("Default", "report", "Saved measurements", report.to_json()))
"""
    did = subprocess.check_output(
        [sys.executable, "-c", code, str(app.data_dir)], text=True, cwd=REPO
    ).strip()
    report = page.context.new_page()
    opened = app.data_dir / "notebooks" / "Readings.ipynb"
    previous = opened.read_bytes()
    try:
        open_page(report, app.url + "/reports/" + did)
        value = report.locator('.ag-row [col-id="power"]')
        expect(value).to_have_text("4242")
        editor = page.locator(".cm-content")
        editor.click()
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.insert_text('dbv.publish("Measurement", [{"nm": 530, "power": 6291}])')
        page.keyboard.press("ControlOrMeta+Enter")
        expect(page.get_by_text("6291", exact=True)).to_be_visible()
        page.keyboard.press("ControlOrMeta+s")
        expect(value).to_have_text("6291")
        replacement = opened.with_suffix(".part")
        replacement.write_bytes(previous)
        replacement.replace(opened)
        expect(value).to_have_text("4242")
        opened.unlink()
        expect(report.get_by_text("Out of date", exact=True)).to_be_visible()
        downloads = []
        report.on("download", lambda item: downloads.append(item))
        report.get_by_role("button", name="Export CSV", exact=True).click()
        expect(report.get_by_text(
            "Check the saved notebook, cell, input and result name.", exact=True
        )).to_be_visible()
        opened.write_bytes(previous)
        expect(report.get_by_text("1 rows loaded.", exact=True)).to_be_visible()
        assert not downloads
    finally:
        report.close()


def check_workbook_tabs_and_hidden_dependencies(app, page, expect):
    from openpyxl import Workbook

    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "Production.xlsx"
        book = Workbook()
        data = book.active
        data.title = "Shift hours"
        data.append(["Code", "Hours"])
        data.append(["A1", 4])
        data.append(["B2", 7])
        rates = book.create_sheet("Rates")
        rates.append(["Code", "Rate"])
        rates.append(["A1", 12])
        rates.append(["B2", 6])
        rates.sheet_state = "hidden"
        rates["D2"] = "='Shift hours'!$B2*B2"
        rates["D3"] = "='Shift hours'!$B3*B3"
        book.create_sheet("Summary")["A1"] = "=SUM(Rates!D2:D3)"
        data["E2"] = "=Summary!A1"
        book.save(source)
        open_page(page, app.url + "/connections")
        frame = active_document(page) if page.locator("iframe.dbv-frame:visible").count() else page
        get = frame.get_by_test_id
        get("excel-import").first.click()
        panel = get("excel-panel")
        panel.get_by_label("Workbook path", exact=True).fill(str(source))
        get("excel-inspect").click()
        get("excel-add").click()
        expect(get("excel-mode")).to_have_count(1)
        get("excel-review").click()
        expect(get("excel-convert")).to_be_disabled()
        panel.get_by_role("combobox", name="Key", exact=True).click()
        frame.get_by_role("option", name="Code", exact=True).click()
        page.keyboard.press("Escape")
        expect(get("excel-confirm")).to_have_count(0)
        get("excel-review").click()
        get("excel-convert").click()
        get("excel-confirm").click()
        wd = get("workbook-panel")
        expect(get("workbook-matrix")).to_contain_text("Summary!A1")
        wd.get_by_text("Worksheet map", exact=True).click()
        tabs = get("workbook-tabs")
        expect(tabs.get_by_role("tab")).to_have_count(3)
        tabs.get_by_role("tab", name="Summary", exact=True).click()
        grid = wd.locator("table").first
        expect(grid).to_contain_text("=SUM(Rates!D2:D3)")
        expect(grid).to_contain_text("90")
        get("workbook-tree").get_by_text("← Rates", exact=True).click()
        expect(grid).to_contain_text("='Shift hours'!$B2*B2")
        get("workbook-tree").get_by_text("→ Summary", exact=True).click()
        expect(grid).to_contain_text("=SUM(Rates!D2:D3)")
        get("workbook-save").click()
        expect(get("workbook-saved")).to_be_visible()


CHECKS: list[Callable] = [
    check_workbook_tabs_and_hidden_dependencies,
    check_linked_report_observes_external_notebook_changes,
    check_notebook_dependency_navigation_and_clear,
    check_grouped_percentage_in_browser_and_download,
    check_access_dialogs_keep_limits_readable,
    check_form_time_fields_save_and_persist,
    check_form_real_conflict_keeps_the_draft,
    check_connection_create_edit_reopen_remove,
    check_menu_asks_before_dropping_a_draft,
    check_date_and_time_pickers_write_iso_values,
    check_database_page_names_closes_and_switches_the_database,
    check_csv_import_with_file_formats_and_a_checked_key,
    check_relationship_diagram_renders,
    check_analysis_chart_images_and_data,
    check_live_analysis_follows_the_editor_in_two_windows,
    check_exports_match_the_filtered_sorted_grid,
    check_analysis_exports_the_rows_shown,
    check_saved_analysis_restores_its_view,
    check_notebook_runs_cells_and_reviews_a_write,
    check_sample_database_examples_open_and_run,
    check_scopes_agree_in_grid_statistics_chart_notebook_and_exports,
    check_live_data_through_edit_discard_save_conflict_and_outage,
    check_layouts_keyboard_and_a_pinned_label_at_three_widths,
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
                evidence = Path(tempfile.gettempdir()) / "dbvisual-evidence"
                evidence.mkdir(exist_ok=True)
                page.screenshot(path=str(evidence / f"failed-{check.__name__}.png"))
                (evidence / f"failed-{check.__name__}.log").write_text(
                    app._stderr.read_text(encoding="utf-8"), encoding="utf-8"
                )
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
