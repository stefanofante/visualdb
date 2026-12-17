"""Page-level tests with NiceGUI's simulated user (no browser, no window).

They open every page and editor against a temporary SQLite database and exercise
the behaviours the December 2026 review found missing: confirmation before a
definition is deleted, a real Applications page, a guard on unsaved master-detail
edits, and the identity check of RLS editors.
"""

from __future__ import annotations

import asyncio
import importlib
import sqlite3
import sys

import pytest
from nicegui import Client, ui
from nicegui.testing import user_simulation

from dbvisual.app import main as app_main
from dbvisual.app import state as app_state
from dbvisual.app.form_service import FieldConfig, FormSpec
from dbvisual.app.identity import set_identity
from dbvisual.app.master_detail_service import MasterDetailSpec
from dbvisual.app.pages.master_detail import build_detail_query
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.rls import identity_changed, open_identity
from dbvisual.app.sheet_service import (
    SheetSpec,
    clear_engine_cache,
    resolve_saved_engine,
)

_SCHEMA = """
create table department(id integer primary key, name text not null);
create table employee(id integer primary key, name text, department_name text,
    department_id integer references department(id), hired date, shift time,
    updated timestamp, salary numeric(12,2));
insert into department values (1,'Sales'),(2,'Service');
insert into employee values
    (1,'Ann','x',1,'2024-01-02','08:30:00','2024-01-02 03:04:05',10.5),
    (2,'Bob','y',2,'2024-02-03','09:00:00','2024-02-03 04:05:06',20.25);
"""


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def user_data(tmp_path, monkeypatch):
    """Point every per-user location (settings, attachments) at ``tmp_path``."""
    for module in (
        "app.app_settings",
        "meta.attachments",
        "meta.secrets",
        "meta.store",
    ):
        monkeypatch.setattr(
            f"dbvisual.{module}.user_data_dir", lambda *_a, **_k: str(tmp_path)
        )
    monkeypatch.setattr(app_state, "_state", None)
    yield tmp_path
    clear_engine_cache()


def _seed(tmp_path) -> dict[str, int]:
    """Create a sample database plus one saved definition of every kind."""
    db = tmp_path / "shop.db"
    con = sqlite3.connect(db)
    con.executescript(_SCHEMA)
    con.commit()
    con.close()

    app_main.bootstrap(tmp_path / "meta.db", use_keyring=False, data_dir=tmp_path)
    state = app_state.get_state()
    cid = state.store.create_connection("shop", "sqlite", database=str(db))
    _engine, md = resolve_saved_engine(state.store.get_connection(cid), state.secrets)
    spec = build_queryspec(
        md,
        "employee",
        ["name", "department_name", "hired", "shift", "updated", "salary"],
        ["department"],
    )

    def save(kind: str, name: str, model) -> int:
        return state.store.create_definition_in("Default", kind, name, model.to_json())

    fields = [FieldConfig(field=c.alias, label=c.alias) for c in spec.columns]
    return {
        "connection": cid,
        "sheet": save(
            "sheet",
            "Emp sheet",
            SheetSpec(
                connection_id=cid,
                spec=spec,
                totals={"salary": "sum"},
                formulas={"double": "salary * 2"},
            ),
        ),
        "form": save(
            "form", "Emp form", FormSpec(connection_id=cid, spec=spec, fields=fields)
        ),
        "report": save(
            "report", "Emp report", ReportSpec(connection_id=cid, spec=spec)
        ),
        "custom": save(
            "report",
            "Custom",
            ReportSpec(
                connection_id=cid, source="custom", custom_sql="select * from employee"
            ),
        ),
        "master_detail": save(
            "master_detail",
            "Dept",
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


_PAGE_MODULES = [
    f"dbvisual.app.pages.{name}"
    for name in (
        "about",
        "analysis",
        "applications",
        "connections",
        "demo_workbooks",
        "forms",
        "help",
        "master_detail",
        "notebooks",
        "reports",
        "schema",
        "settings",
        "sheets",
    )
]


def _register_pages() -> None:
    """Run the ``@ui.page`` decorators again on the current NiceGUI app."""
    for name in _PAGE_MODULES:
        sys.modules.pop(name, None)
    for name in _PAGE_MODULES:
        importlib.import_module(name)


def _root() -> None:
    ui.label("root")


@pytest.fixture
async def user(user_data):
    """A simulated browser user on a fresh app with DBVisual's pages registered.

    The simulation starts from an app without routes, so the pages are
    registered on entry and once more afterwards for the tests that follow.
    On exit NiceGUI unloads every module that owns a page route *and its parent
    packages*; forgetting the routes first keeps the ``dbvisual`` package
    objects that other test modules already hold.
    """
    try:
        async with user_simulation(_root) as simulated:
            _register_pages()
            yield simulated
            Client.page_routes.clear()
    finally:
        _register_pages()


@pytest.mark.anyio
async def test_every_page_and_editor_opens(user, user_data) -> None:
    if True:
        ids = _seed(user_data)
        pages = {
            "/connections": "Connections",
            "/schema": "Database (schema)",
            "/sheets": "Emp sheet",
            "/forms": "Emp form",
            "/reports": "Emp report",
            "/master-detail": "Dept",
            "/settings": "Local REST API",
            "/about": "About",
            f"/sheets/{ids['sheet']}": "Page 1 · 2 rows",
            f"/forms/{ids['form']}": "Record 1 of 2",
            f"/reports/{ids['custom']}": "Custom",
            f"/master-detail/{ids['master_detail']}": "Master 1 of 2",
        }
        for path, expected in pages.items():
            await user.open(path)
            await user.should_see(expected)

        # The report loads through a timer and a worker thread.
        await user.open(f"/reports/{ids['report']}")
        await asyncio.sleep(0.5)
        await user.should_see("2 rows loaded.")

        for path, button in {
            "/sheets": "New sheet",
            "/forms": "New form",
            "/reports": "New report",
            "/master-detail": "New",
            "/connections": "New connection",
        }.items():
            await user.open(path)
            user.find(button).click()
            await user.should_see("Cancel")


@pytest.mark.anyio
async def test_deleting_a_definition_asks_first(user, user_data) -> None:
    if True:
        ids = _seed(user_data)
        store = app_state.get_state().store
        store.create_view(ids["sheet"], "mine", {})
        store.create_webhook(ids["sheet"], "employee", "notify", ["created"])

        await user.open("/sheets")
        user.find(marker="delete-definition").click()
        await user.should_see("Delete sheet “Emp sheet”?")
        await user.should_see("1 saved view(s) are deleted with it.")
        await user.should_see("1 webhook(s) are deleted with it.")
        user.find("Cancel").click()
        await asyncio.sleep(0.1)
        assert store.get_definition(ids["sheet"]) is not None
        assert store.count_views(ids["sheet"]) == 1

        user.find(marker="delete-definition").click()
        await user.should_see("Delete sheet “Emp sheet”?")
        user.find(marker="confirm-action").click()
        await user.should_see("No saved sheets.")
        assert store.get_definition(ids["sheet"]) is None


@pytest.mark.anyio
async def test_applications_page_lists_real_content(user, user_data) -> None:
    if True:
        _seed(user_data)
        await user.open("/applications")
        await user.should_see("Default")
        await user.should_see("5 definition(s)")
        for name in ("Emp sheet", "Emp form", "Emp report", "Custom", "Dept"):
            await user.should_see(name)
        await user.should_not_see("Coming soon")


@pytest.mark.anyio
async def test_master_detail_navigation_guards_unsaved_edits(user, user_data) -> None:
    if True:
        ids = _seed(user_data)
        await user.open(f"/master-detail/{ids['master_detail']}")
        await user.should_see("Master 1 of 2")

        # Without edits, moving on is immediate.
        user.find(marker="next-master").click()
        await user.should_see("Master 2 of 2")
        user.find(marker="previous-master").click()
        await user.should_see("Master 1 of 2")

        # With an edited master field, the page asks before discarding it.
        name = next(
            e for e in user.find(ui.input).elements if e.props.get("label") == "name"
        )
        name.value = "Sales (edited)"
        user.find(marker="next-master").click()
        await user.should_see("Discard unsaved changes?")
        user.find("Cancel").click()
        await asyncio.sleep(0.1)
        await user.should_see("Master 1 of 2")
        assert name.value == "Sales (edited)"

        user.find(marker="next-master").click()
        await user.should_see("Discard unsaved changes?")
        user.find(marker="confirm-action").click()
        await user.should_see("Master 2 of 2")


@pytest.mark.anyio
async def test_form_navigation_asks_the_same_question(user, user_data) -> None:
    ids = _seed(user_data)
    await user.open(f"/forms/{ids['form']}")
    await user.should_see("Record 1 of 2")
    name = next(
        e for e in user.find(ui.input).elements if e.props.get("label") == "name"
    )
    name.value = "Ann (edited)"

    user.find(marker="next-record").click()
    await user.should_see("Discard unsaved changes?")
    user.find("Cancel").click()
    await asyncio.sleep(0.1)
    await user.should_see("Record 1 of 2")
    assert name.value == "Ann (edited)"

    user.find(marker="next-record").click()
    await user.should_see("Discard unsaved changes?")
    user.find(marker="confirm-action").click()
    await user.should_see("Record 2 of 2")


def test_rls_editor_requires_and_tracks_the_identity(user_data) -> None:
    postgres = {"id": 1, "dialect": "postgresql"}
    sqlite = {"id": 2, "dialect": "sqlite"}

    with pytest.raises(ValueError, match="Set your local identity"):
        open_identity(postgres, True)
    assert open_identity(sqlite, True) == ("", {})  # the flag is ignored elsewhere
    assert open_identity(postgres, False) == ("", {})

    set_identity("ann@example.test")
    identity, settings = open_identity(postgres, True)
    assert (identity, settings) == (
        "ann@example.test",
        {"app.current_user_email": "ann@example.test"},
    )
    assert not identity_changed(postgres, True, identity)

    # Changing the identity invalidates RLS editors opened under the old one.
    set_identity("bob@example.test")
    assert identity_changed(postgres, True, identity)
    assert not identity_changed(postgres, False, identity)
    assert not identity_changed(sqlite, True, identity)


@pytest.mark.anyio
async def test_about_copy_diagnostics_confirms(user, monkeypatch):
    from unittest.mock import Mock

    write = Mock(return_value=None)
    monkeypatch.setattr(ui.clipboard, "write", write)
    await user.open("/about")
    user.find(kind=ui.button, content="Copy").click()
    await user.should_see("Diagnostics copied to the clipboard.")
    write.assert_called_once()


@pytest.mark.anyio
async def test_connection_dialog_saves_schema_list(user, user_data):
    _seed(user_data)
    await user.open("/connections")
    user.find("New connection").click()
    inputs = list(user.find(ui.input).elements)
    next(e for e in inputs if e.props.get("label") == "Connection name").value = "With schemas"
    next(e for e in inputs if e.props.get("label") == "Database file").value = str(user_data / "shop.db")
    next(e for e in user.find(ui.textarea).elements if e.props.get("label", "").startswith("Schemas")).value = "main\n"
    user.find(kind=ui.button, content="Save").click()
    await user.should_see("With schemas")
    saved = next(c for c in app_state.get_state().store.list_connections() if c["name"] == "With schemas")
    assert saved["schemas"] == ["main"]


@pytest.mark.anyio
async def test_sheet_formula_from_toolbar_survives_reopen(user, user_data):
    ids = _seed(user_data)
    url = f"/sheets/{ids['sheet']}"
    await user.open(url)
    await user.should_see("Page 1", retries=60)
    user.find("Add calculated column").click()
    await user.should_see("Save column")
    user.find(kind=ui.input, content="Column name").type("annual")
    user.find(kind=ui.textarea, content="Expression").type("=double * 12")
    await user.should_see("252")
    user.find("Save column").click()
    await user.should_not_see("Save column", retries=100)
    await user.open(url)
    await user.should_see("Page 1", retries=60)
    grids = user.find(kind=ui.aggrid).elements
    assert any(g.options.get("rowData") and g.options["rowData"][0].get("annual") == 252
               for g in grids)


@pytest.mark.anyio
async def test_structure_shows_each_successive_ddl_change(
    user, user_data, monkeypatch
) -> None:
    import gc
    from contextlib import closing
    from dbvisual.app import workspace

    refresh = workspace.refresh

    def refresh_after_dialog_cleanup():
        # A closed dialog can be collected as soon as the old table list is cleared.
        gc.collect()
        refresh()

    monkeypatch.setattr(workspace, "refresh", refresh_after_dialog_cleanup)
    ids = _seed(user_data)
    await user.open(f"/schema?connection_id={ids['connection']}&action=structure")
    await user.should_see("Create table", retries=100)
    for name in ("items", "contacts", "deliveries"):
        user.find(kind=ui.button, content="Create table").click()
        user.find(kind=ui.input, content="Table name").type(name)
        user.find(kind=ui.button, content="Review DDL").click()
        user.find(kind=ui.button, content="Execute").click()
        await user.should_see(kind=ui.expansion, content=name, retries=60)
        with closing(sqlite3.connect(user_data / "shop.db")) as db:
            assert db.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone() == (0,)
