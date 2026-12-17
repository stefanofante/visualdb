"""Connections page: list, create, edit, test, remove, and browse schema.

A saved connection has two parts: a row in the metadata store (type, address,
file path, user, driver options) and, in the secret store, its password and the
passphrase of an encrypted file. The two stores cannot share a transaction;
:mod:`dbvisual.app.connection_profiles` orders the writes and undoes the first
when the second fails.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi.responses import RedirectResponse
from nicegui import app, run, ui
from platformdirs import user_documents_path
from sqlalchemy.exc import SQLAlchemyError

from dbvisual.app import workspace
from dbvisual.app.components import opening
from dbvisual.app.components.common import confirm
from dbvisual.app.components.database_picker import choose_database_file
from dbvisual.app.connection_profiles import (
    ProfileError,
    create_profile,
    enc_secret_key,
    remove_profile,
    row_values,
    update_profile,
)
from dbvisual.app.database_files import create_database_file, existing_database_path
from dbvisual.app.open_database import profile_name
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state
from dbvisual.core.connections import (
    FILE_DIALECTS,
    ConnectionConfig,
    build_engine,
    connection_error,
)
from dbvisual.core.resources import (
    captions,
    details,
    endpoint,
    inspect_file,
    public_options,
    verified_file,
)
from dbvisual.i18n import join_text
from dbvisual.i18n import t as tr

# Dialects offered in the UI (label -> value expected by the core).
_DIALECTS = {
    "PostgreSQL": "postgresql",
    "MySQL / MariaDB": "mysql",
    "SQL Server": "mssql",
    "Oracle": "oracle",
    "SQLite": "sqlite",
    "DuckDB": "duckdb",
    "SQLite encrypted (SQLCipher)": "sqlcipher",
}

# Dialects that use a file passphrase (encryption at rest).
_ENCRYPTED_DIALECTS = {"sqlcipher", "duckdb"}

# Example driver options shown as the placeholder of the options box.
_OPTION_HINTS = {
    "mssql": "driver=ODBC Driver 18 for SQL Server\nTrustServerCertificate=yes",
    "postgresql": "sslmode=require",
    "mysql": "charset=utf8mb4",
    "oracle": "service_name=XEPDB1",
}

logger = logging.getLogger("dbvisual.connections")


def _parse_options(text: str) -> dict[str, str]:
    """Parse ``key=value`` lines into driver URL options.

    Raises ``ValueError`` naming the first line that is not ``key=value``.
    """
    options: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        key, sep, value = line.partition("=")
        if not sep or not key.strip():
            raise ValueError(
                tr(
                    "connections.write_driver_options_as_key_value_found_acdce2",
                    line="…",
                )
            )
        if not public_options({key.strip(): value.strip()}):
            raise ValueError(tr("workspace.private"))
        options[key.strip()] = value.strip()
    return options


def _definitions_using(connection_id: int) -> int:
    """Count the saved definitions whose specification names this connection."""
    count = 0
    for definition in get_state().store.list_definitions():
        try:
            spec = json.loads(definition["queryspec_json"])
        except ValueError:
            continue
        if isinstance(spec, dict) and spec.get("connection_id") == connection_id:
            count += 1
    return count


_enc_secret_key = enc_secret_key


def _to_config(data: dict[str, Any], password: str | None) -> ConnectionConfig:
    """Build a :class:`ConnectionConfig` from raw form ``data``."""
    port = data.get("port")
    return ConnectionConfig(
        dialect=data["dialect"],
        host=data.get("host") or None,
        port=int(port) if port else None,
        database=data.get("database") or None,
        username=data.get("username") or None,
        password=password or None,
        query=data.get("options") or {},
        encryption_key=data.get("passphrase") or None,
        # Testing or saving a connection must never create the file it names.
        must_exist=True,
    )


def _create_database_dialog(on_saved) -> None:
    store = get_state().store
    documents = user_documents_path()
    with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full gap-3"):
        ui.label(tr("connections.create_database_f66ad9")).classes(
            "text-lg font-semibold"
        )
        dialect = ui.select(
            {
                "sqlite": tr("connections.sqlite_9f09cc"),
                "duckdb": tr("connections.duckdb_2b611c"),
            },
            value="sqlite",
            label=tr("connections.database_type_dfbea0"),
        ).classes("w-full")
        filename = ui.input(
            tr("connections.file_name_09979a"),
            placeholder=tr("connections.practice_3e15ac"),
        ).classes("w-full")
        folder = ui.input(
            tr("database_picker.folder_30baa2"),
            value=str(documents if documents.is_dir() else Path.home()),
        ).classes("w-full")
        window = app.native.main_window
        if window is not None:

            async def browse() -> None:
                import webview

                folder_mode = (
                    webview.FileDialog.FOLDER
                    if hasattr(webview, "FileDialog")
                    else webview.FOLDER_DIALOG
                )
                selected = await window.create_file_dialog(
                    folder_mode, directory=folder.value
                )
                if selected:
                    folder.set_value(
                        selected if isinstance(selected, str) else selected[0]
                    )

            ui.button(
                tr("connections.choose_folder_1838a4"),
                icon="folder_open",
                on_click=browse,
            ).props("outline")

        result = ui.label("").classes("text-sm text-red-700")

        def create() -> None:
            try:
                path = create_database_file(dialect.value, folder.value, filename.value)
            except (OSError, ValueError, ImportError, SQLAlchemyError) as exc:
                result.set_text(str(exc))
                return
            try:
                cid = store.create_connection(
                    name=profile_name(store, path.name), alias=path.name,
                    dialect=dialect.value, database=str(path)
                )
            except SQLAlchemyError as exc:
                result.set_text(
                    tr(
                        "connections.database_created_at_path_the_connection_could_a07e82",
                        path=path,
                        exc=exc,
                    )
                )
                return
            dialog.close()
            on_saved()
            opening.opened(cid)
            store.record_open(store.get_connection(cid))
            ui.notify(
                tr(
                    "connections.database_created_path_name_2b36f2", path_name=path.name
                ),
                type="positive",
            )

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("connections.create_6e157c"), on_click=create).props(
                "color=primary"
            )
    dialog.open()


def _connection_dialog(on_saved, existing: dict[str, Any] | None = None, *, server=False) -> None:
    """Open the new/edit connection dialog. ``on_saved`` refreshes the list.

    When editing, the database type is fixed and empty secret fields mean
    "keep the stored value".
    """
    state = get_state()
    fields: dict[str, Any] = {}
    editing = existing is not None
    saved = existing or {}

    suggested_name = ""
    with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full gap-3"):
        ui.label(
            tr("connections.b3171b22b733")
            if editing
            else tr("connections.new_connection_ac979f")
        ).classes("text-lg font-semibold")
        if not editing:
            ui.button(
                tr("database.open_demo"),
                icon="folder_open",
                on_click=opening.demo,
            ).props("flat")
        fields["dialect"] = ui.select(
            {v: k for k, v in _DIALECTS.items()},
            label=tr("connections.database_type_dfbea0"),
            value=saved.get("dialect", "postgresql" if server else "sqlite"),
        ).classes("w-full")
        if editing:
            fields["dialect"].disable()
        fields["name"] = ui.input(
            tr("connections.connection_name_5584ef"), value=saved.get("name", "")
        ).classes("w-full")

        async def browse() -> None:
            nonlocal suggested_name
            dialect = fields["dialect"].value
            try:
                browse_button.disable()
                selected = await choose_database_file(dialect, file_path.value or "")
            except (OSError, RuntimeError) as exc:
                report_error(f"Could not open the file browser: {exc}")
                return
            finally:
                browse_button.enable()
            if selected and fields["dialect"].value == dialect:
                file_path.set_value(selected)
                if not fields["name"].value or fields["name"].value == suggested_name:
                    suggested_name = Path(selected).stem
                    fields["name"].set_value(suggested_name)

        local_saved = saved.get("dialect") in FILE_DIALECTS
        with ui.row().classes("w-full items-center gap-2") as file_row:
            file_path = ui.input(
                tr("connections.database_file_cfbd54"),
                value=saved.get("database", "") if local_saved else "",
            ).classes("min-w-0 grow")
            browse_button = ui.button(
                tr("connections.browse_c1b20f"), icon="folder_open", on_click=browse
            ).props("outline no-caps")
        fields["host"] = ui.input(
            tr("connections.host_3960ec"), value=saved.get("host") or ""
        ).classes("w-full")
        fields["port"] = ui.number(
            tr("connections.port_fe0351"), value=saved.get("port"), format="%d"
        ).classes("w-full")
        fields["database"] = ui.input(
            tr("connections.database_name_83956a"),
            value="" if local_saved else saved.get("database") or "",
        ).classes("w-full")
        fields["username"] = ui.input(
            tr("connections.username_84c290"), value=saved.get("username") or ""
        ).classes("w-full")
        keep = " (leave empty to keep the stored one)" if editing else ""
        fields["password"] = ui.input(
            tr("help.8be3c943b160") + keep, password=True
        ).classes("w-full")
        fields["passphrase"] = ui.input(
            tr("connections.file_passphrase_8b0b8e"), password=True
        ).classes("w-full")
        fields["options"] = (
            ui.textarea(
                tr("connections.driver_options_optional_one_key_value_per_35b447"),
                value=join_text(
                    "\n", (f"{k}={v}" for k, v in public_options(saved.get("options")).items())
                ),
            )
            .props("autogrow")
            .classes("w-full")
        )
        fields["schemas"] = (
            ui.textarea(
                tr("connections.schemas_one_per_line_empty_uses_the_51b8a8"),
                value=join_text("\n", saved.get("schemas") or []),
            )
            .props("autogrow")
            .classes("w-full")
        )
        result = ui.label("").props('role="status"').classes("text-sm")

        def report_error(message: str) -> None:
            result.classes(replace="text-sm text-red-700")
            result.set_text(message)

        def show_fields() -> None:
            dialect = fields["dialect"].value
            local = dialect in FILE_DIALECTS
            file_row.set_visibility(local)
            for key in ("host", "port", "database", "username", "password", "options"):
                fields[key].set_visibility(not local)
            hint = _OPTION_HINTS.get(dialect, "").replace("\n", " · ")
            fields["options"].props(f'placeholder="{hint}"')
            fields["passphrase"].set_visibility(dialect in _ENCRYPTED_DIALECTS)
            label = (
                "File passphrase (required)"
                if dialect == "sqlcipher"
                else "File passphrase (encrypted DuckDB only)"
            )
            fields["passphrase"].set_label(label + keep)

        fields["dialect"].on_value_change(lambda _: show_fields())
        for field in [*fields.values(), file_path]:
            field.on_value_change(lambda _: result.set_text(""))
        show_fields()

        def collect() -> tuple[dict[str, Any], str | None]:
            """Read the form; secrets left empty while editing fall back to the stored ones."""
            dialect = fields["dialect"].value
            local = dialect in FILE_DIALECTS
            database = fields["database"].value
            if local:
                database = existing_database_path(file_path.value or "")
            passphrase = (
                fields["passphrase"].value if dialect in _ENCRYPTED_DIALECTS else None
            )
            password = None if local else fields["password"].value or None
            if editing:
                passphrase = passphrase or state.secrets.get_secret(
                    _enc_secret_key(saved["id"])
                )
                if not local:
                    password = password or state.secrets.get_password(saved["id"])
            data = {
                "name": (fields["name"].value or "").strip(),
                "dialect": dialect,
                "database": database,
                "host": None if local else fields["host"].value,
                "port": None if local else fields["port"].value,
                "username": None if local else fields["username"].value,
                "passphrase": passphrase,
                "options": {} if local else _parse_options(fields["options"].value),
                "schemas": [
                    name.strip()
                    for name in (fields["schemas"].value or "").splitlines()
                    if name.strip()
                ],
            }
            if dialect == "sqlcipher" and not data["passphrase"]:
                raise ValueError(
                    tr(
                        "connections.enter_the_passphrase_for_this_encrypted_sqlite_85f200"
                    )
                )
            return data, password

        async def on_test() -> None:
            try:
                data, password = collect()
                def probe():
                    engine = build_engine(_to_config(data, password))
                    try:
                        return connection_error(engine)
                    finally:
                        engine.dispose()
                problem = await run.io_bound(probe)
            except Exception:
                problem = True
            if problem is None:
                result.set_text(tr("connections.connection_succeeded_82290b"))
                result.classes(replace="text-sm text-green-700")
            else:
                report_error(tr("workspace.invalid" if fields["dialect"].value in FILE_DIALECTS
                                else "workspace.server_error"))

        def on_save():
            # A distinct advanced file profile needs no modal confirmation.
            if not editing and fields["dialect"].value in FILE_DIALECTS:
                try:
                    data, _ = collect()
                    if not data["name"]:
                        raise ValueError(tr("connections.enter_a_name_for_this_connection_e35096"))
                    if not any(r["dialect"] == data["dialect"] and
                               r["canonical"] == data["database"] and r["schemas"] == data["schemas"]
                               for r in state.store.list_connections()):
                        save_new(data, None, data.get("passphrase"))
                        dialog.close()
                        on_saved()
                        return
                except (ValueError, OSError, ProfileError) as exc:
                    report_error(str(exc))
                    return
            return save_with_confirmation()

        def save_new(data, password, passphrase):
            values = row_values(data)
            values["alias"] = values["name"]
            values["name"] = profile_name(state.store, values["name"])
            return create_profile(state, dialect=data["dialect"], values=values,
                                  password=password, passphrase=passphrase)

        async def save_with_confirmation() -> None:
            try:
                data, _effective_password = collect()
                if not data["name"]:
                    raise ValueError(
                        tr("connections.enter_a_name_for_this_connection_e35096")
                    )
            except (ValueError, OSError) as exc:
                report_error(str(exc))
                return
            dialect = data["dialect"]
            local = dialect in FILE_DIALECTS
            # Only what was typed is written; an empty secret field keeps the
            # stored value when editing.
            typed_password = None if local else fields["password"].value or None
            typed_passphrase = (
                fields["passphrase"].value or None
                if dialect in _ENCRYPTED_DIALECTS
                else None
            )
            try:
                if editing:
                    if any(tab.cid == saved["id"] for w in workspace._windows.values() for tab in w.tabs):
                        report_error(tr("workspace.close_first"))
                        return
                    if local:
                        file = inspect_file(data["database"])
                        if saved["stamp"] and saved["stamp"] != file.stamp:
                            report_error(tr("workspace.replaced"))
                            return
                        if not saved["stamp"] or saved["canonical"] != file.path:
                            if not await confirm(tr("workspace.reconnect"), file.path,
                                                 tr("common.save"), danger=False):
                                return
                    elif endpoint(saved) != endpoint(data) and not await confirm(
                            tr("workspace.reconnect"), details(data), tr("common.save"), danger=False):
                        return
                    update_profile(
                        state,
                        saved["id"],
                        values=row_values(data),
                        password=typed_password,
                        passphrase=typed_passphrase,
                    )
                    if saved.get("alias") == saved["name"] and data["name"] != saved["name"]:
                        state.store.update_binding(saved["id"], alias=data["name"])
                    if local and not saved["canonical"]:
                        state.store.update_binding(saved["id"], stamp=file.stamp, canonical=file.path)
                else:
                    peers = state.store.list_connections()
                    same = [r for r in peers if r["dialect"] == dialect and (
                        r["canonical"] == data["database"] and r["schemas"] == data["schemas"]
                        if local else endpoint(r) == endpoint(data))]
                    if same and not await confirm(tr("workspace.duplicate"), details(same[0]),
                                                  tr("workspace.separate"), danger=False):
                        return
                    cid = save_new(data, typed_password, typed_passphrase)
            except ProfileError as exc:
                report_error(str(exc))
                # The list may have changed (e.g. a profile saved without its
                # credentials): show its real state behind the dialog.
                on_saved()
                return
            dialog.close()
            on_saved()
            if server and not editing:
                await opening.select_saved(state.store.get_connection(cid))

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("webhooks_ui.test_640ab2"), on_click=on_test).props("outline")
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("common.save"), on_click=on_save).props("color=primary")

    dialog.open()


@ui.page("/")
def index() -> RedirectResponse:
    """Let the native view bind file drops to the catalogue on its first load."""
    return RedirectResponse(workspace.catalogue)


@ui.page("/connections")
def connections_page(new: str = "") -> None:
    state = get_state()
    with frame(active="/connections"):
        ui.add_css("""
            .dbv-home-row {border-bottom:1px solid #94a3b849;padding:7px 4px;display:grid;
                grid-template-columns:minmax(0,1fr) minmax(70px,12%) minmax(100px,14%) 100px 36px;
                align-items:center;gap:6px;cursor:default}
            .dbv-home-row:hover,.dbv-home-row:focus-within {background:#2184ae0e}
            .dbv-home-row:focus-visible {outline:2px solid #308cca}
            @media(max-width:780px){
                .dbv-home-row{grid-template-columns:1fr auto auto}
                .dbv-home-row>.dbv-status,.dbv-home-row>.dbv-date{grid-row:2;font-size:11px}
            }
        """)
        with ui.row().classes("w-full items-center gap-2"):
            ui.label(tr("workspace.home")).classes("text-lg font-semibold")
            ui.space()
            ui.button(tr("connections.new_connection_ac979f"), icon="tune",
                      on_click=lambda: _connection_dialog(refresh)).props("flat dense no-caps")
        with ui.row().classes("items-center w-full gap-2"):
            ui.button(tr("connections.open_database_7051b8"), icon="folder_open",
                      on_click=opening.open_dialog).props("no-caps")
            ui.button(tr("connections.create_database_f66ad9"), icon="add_box",
                      on_click=lambda: _create_database_dialog(refresh)).props("outline no-caps")
            ui.button(tr("workspace.server"), icon="dns",
                      on_click=lambda: _connection_dialog(refresh, server=True)).props("outline no-caps")
            from dbvisual.app.components.excel import button as excel_button
            excel_button(refresh=lambda: refresh())
            from dbvisual.app.components.reconciliation import button as compare_button
            compare_button()
            ui.button(tr("database.open_demo"), icon="science",
                      on_click=opening.demo).props("flat no-caps")

        container = ui.column().classes("w-full gap-0")

        def rename(row):
            with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full"):
                name = ui.input(tr("workspace.alias"), value=row["alias"] or row["name"]).classes("w-full")
                def apply():
                    if name.value.strip():
                        state.store.update_binding(row["id"], alias=name.value.strip())
                        dialog.close()
                        refresh()
                name.on("keydown.enter", apply)
                ui.button(tr("common.save"), on_click=apply)
            dialog.open()

        async def remove(row):
            if any(tab.cid == row["id"] for w in workspace._windows.values() for tab in w.tabs):
                ui.notify(tr("workspace.close_first"), type="warning")
                return
            impact = tr("workspace.impact", count=_definitions_using(row["id"]))
            if not await confirm(tr("workspace.remove"), details(row) + "\n" + impact, tr("workspace.remove")):
                return
            try:
                warnings = remove_profile(state, row["id"])
            except ProfileError as exc:
                ui.notify(str(exc), type="negative")
                return
            for warning in warnings:
                ui.notify(warning, type="warning", multi_line=True)
            refresh()

        def forget(row):
            state.store.update_binding(row["id"], recent=0)
            refresh()

        def menu(row):
            ui.menu_item(tr("analysis_host.open_cf9b77"), on_click=lambda: opening.select_saved(row))
            ui.menu_item(tr("workspace.alias"), on_click=lambda: rename(row))
            ui.menu_item(tr("connections.b3171b22b733"), on_click=lambda: _connection_dialog(refresh, row))
            opening.actions(row)
            ui.separator()
            if row["recent"]:
                ui.menu_item(tr("workspace.forget"), on_click=lambda: forget(row))
            ui.menu_item(tr("workspace.remove"), on_click=lambda: remove(row))

        def line(row, title):
            with ui.element("div").classes("dbv-home-row w-full").props("tabindex=0") as item:
                item.on("dblclick", lambda: opening.select_saved(row))
                item.on("keydown.enter.self.prevent", lambda: opening.select_saved(row))
                with ui.column().classes("gap-0 min-w-0"):
                    with ui.row().classes("items-center gap-2"):
                        ui.label(title).classes("font-semibold")
                        ui.badge(row["dialect"]).props("outline")
                    ui.label(details(row)).classes("text-xs opacity-80 break-all select-text")
                status = ui.label(tr("workspace.unknown")).classes("dbv-status text-xs")
                date = row["last_opened"]
                ui.label(datetime.fromisoformat(date).astimezone().strftime("%Y-%m-%d %H:%M")
                         if date else "—").classes("dbv-date text-xs")
                ui.button(tr("analysis_host.open_cf9b77"), icon="open_in_new",
                          on_click=lambda: opening.select_saved(row)).props("flat dense no-caps")
                with ui.button(icon="more_vert").props("flat dense").tooltip(tr("shell.menu_57f5f5")):
                    with ui.menu():
                        menu(row)
                with ui.context_menu():
                    menu(row)
            async def check():
                try:
                    file = await run.io_bound(verified_file, row)
                    key = "workspace.readonly" if file and file.read_only else "workspace.available"
                except ValueError:
                    key = "workspace.changed"
                except (OSError, RuntimeError, TypeError):
                    key = "workspace.unavailable"
                if not status.is_deleted:
                    status.set_text(tr(key))
            if row["dialect"] in FILE_DIALECTS:
                ui.timer(0.01, check, once=True)

        def refresh():
            container.clear()
            rows = state.store.list_connections()
            names = captions(rows)
            with container:
                for recent, key in [(True, "workspace.recent"), (False, "connections.connections_8f3509")]:
                    group = [r for r in rows if bool(r["recent"]) == recent]
                    if not group and recent:
                        continue
                    ui.label(tr(key)).classes("font-semibold mt-3 mb-1")
                    if not group:
                        ui.label(tr("connections.no_saved_connections_405db1")).classes("opacity-70")
                    for row in sorted(group, key=lambda x: x["last_opened"] or "", reverse=True):
                        line(row, names[row["id"]])
            with container:
                workspace.refresh()

        workspace.on_activate(refresh)
        refresh()
        if new:
            ui.timer(0, opening.open_dialog, once=True)
