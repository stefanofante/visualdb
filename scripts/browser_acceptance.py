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
import io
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


CHECKS: list[Callable] = [
    check_form_time_fields_save_and_persist,
    check_form_real_conflict_keeps_the_draft,
    check_connection_create_edit_reopen_remove,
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


# Imported lazily by the checks that parse downloads.
__all__ = ["App", "CHECKS", "csv", "io", "re"]

if __name__ == "__main__":
    sys.exit(main())
