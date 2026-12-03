"""Connections page: list, create, edit, test, remove, and browse schema.

A saved connection has two parts: a row in the metadata store (type, address,
file path, user, driver options) and, in the secret store, its password and the
passphrase of an encrypted file. The two stores cannot share a transaction;
:mod:`dbvisual.app.connection_profiles` orders the writes and undoes the first
when the second fails.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

import json
import logging
from pathlib import Path
from typing import Any

from nicegui import app, ui
from platformdirs import user_documents_path
from sqlalchemy.exc import SQLAlchemyError

from dbvisual.app.components.common import confirm, icon_button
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
from dbvisual.app.sheet_service import config_from_connection
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state
from dbvisual.core.connections import (
    FILE_DIALECTS,
    ConnectionConfig,
    build_engine,
    connection_error,
)
from dbvisual.core.introspect import (
    detect_foreign_keys,
    get_columns,
    list_tables,
    reflect_schema,
)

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
                    line=line,
                )
            )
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
                store.create_connection(
                    name=path.stem, dialect=dialect.value, database=str(path)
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


def _connection_dialog(on_saved, existing: dict[str, Any] | None = None) -> None:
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
                on_click=lambda: ui.navigate.to("/schema?demo=1"),
            ).props("flat")
        fields["dialect"] = ui.select(
            {v: k for k, v in _DIALECTS.items()},
            label=tr("connections.database_type_dfbea0"),
            value=saved.get("dialect", "sqlite"),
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
                    "\n", (f"{k}={v}" for k, v in (saved.get("options") or {}).items())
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

        def on_test() -> None:
            try:
                data, password = collect()
                engine = build_engine(_to_config(data, password))
                try:
                    problem = connection_error(engine)
                finally:
                    engine.dispose()
            except Exception as exc:  # driver missing / bad params
                report_error(str(exc))
                return
            if problem is None:
                result.set_text(tr("connections.connection_succeeded_82290b"))
                result.classes(replace="text-sm text-green-700")
            else:
                report_error(f"Connection failed. {problem}")

        def on_save() -> None:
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
                    update_profile(
                        state,
                        saved["id"],
                        values=row_values(data),
                        password=typed_password,
                        passphrase=typed_passphrase,
                    )
                else:
                    create_profile(
                        state,
                        dialect=dialect,
                        values=row_values(data),
                        password=typed_password,
                        passphrase=typed_passphrase,
                    )
            except ProfileError as exc:
                report_error(str(exc))
                # The list may have changed (e.g. a profile saved without its
                # credentials): show its real state behind the dialog.
                on_saved()
                return
            dialog.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("webhooks_ui.test_640ab2"), on_click=on_test).props("outline")
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("common.save"), on_click=on_save).props("color=primary")

    dialog.open()


def _schema_dialog(connection: dict[str, Any]) -> None:
    """Connect using ``connection`` and show tables, columns and FKs."""
    state = get_state()
    password = state.secrets.get_password(connection["id"])
    encryption_key = state.secrets.get_secret(_enc_secret_key(connection["id"]))
    with ui.dialog() as dialog, ui.card().classes("w-[720px] h-[560px] gap-3"):
        ui.label(
            tr(
                "connections.schema_connection_name_498377",
                connection_name=connection["name"],
            )
        ).classes("text-lg font-semibold")
        body = ui.column().classes("w-full grow overflow-auto")

        try:
            config = config_from_connection(
                connection, password, encryption_key=encryption_key
            )
            engine = build_engine(config)
            try:
                metadata = reflect_schema(engine, schemas=connection.get("schemas"))
                tables = list_tables(metadata)
            finally:
                engine.dispose()
        except Exception as exc:
            with body:
                ui.label(
                    tr("connections.unable_to_read_the_schema_exc_c14eb2", exc=exc)
                ).classes("text-red-600")
            with ui.row().classes("w-full justify-end"):
                ui.button(
                    tr("analysis_view.close_bbfa77"), on_click=dialog.close
                ).props("flat")
            dialog.open()
            return

        with body:
            if not tables:
                ui.label(
                    tr("connections.no_tables_found_open_database_to_create_18b4b7")
                )
            for table in tables:
                columns = get_columns(metadata, table)
                fks = detect_foreign_keys(metadata, table)
                with ui.expansion(table, icon="table_chart").classes("w-full"):
                    ui.aggrid(
                        {
                            "columnDefs": [
                                {
                                    "headerName": tr("connections.column_65ba00"),
                                    "field": "name",
                                },
                                {
                                    "headerName": tr("analysis_view.type_3deb74"),
                                    "field": "type",
                                },
                                {
                                    "headerName": tr("connections.nullable_1804c9"),
                                    "field": "nullable",
                                },
                                {
                                    "headerName": tr("connections.pk_e14e74"),
                                    "field": "pk",
                                },
                            ],
                            "rowData": [
                                {
                                    "name": c.name,
                                    "type": c.type,
                                    "nullable": c.nullable,
                                    "pk": c.primary_key,
                                }
                                for c in columns
                            ],
                        }
                    ).classes("h-48")
                    if fks:
                        ui.label(tr("connections.foreign_keys_59ede0")).classes(
                            "text-sm font-semibold mt-2"
                        )
                        for fk in fks:
                            ui.label(
                                f"{fk.local_col} → {fk.remote_table}.{fk.remote_col}"
                            ).classes("text-sm font-mono")

        with ui.row().classes("w-full justify-end"):
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )

    dialog.open()


@ui.page("/")
def index() -> None:
    """Redirect the root to the connections page."""
    ui.navigate.to("/connections")


@ui.page("/connections")
def connections_page(new: str = "") -> None:
    """Render the saved-connections list with actions.

    ``?new=1`` opens the New connection dialog at once: it is where **Open
    another database** on the Database page leads.
    """
    state = get_state()

    with frame(active="/connections"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(tr("connections.connections_8f3509")).classes("text-2xl font-bold")
            with ui.row().classes("items-center gap-2"):
                ui.button(
                    tr("connections.create_database_f66ad9"),
                    icon="create_new_folder",
                    on_click=lambda: _create_database_dialog(refresh),
                ).props("outline")
                ui.button(
                    tr("connections.new_connection_ac979f"),
                    icon="add",
                    on_click=lambda: _connection_dialog(refresh),
                ).props("color=primary")

        container = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            container.clear()
            rows = state.store.list_connections()
            with container:
                if not rows:
                    ui.label(tr("connections.no_saved_connections_405db1")).classes(
                        "text-gray-500"
                    )
                    return
                for conn in rows:
                    with ui.card().classes("w-full"):
                        with ui.row().classes("w-full items-center justify-between"):
                            with ui.column().classes("gap-0"):
                                ui.label(conn["name"]).classes("font-semibold")
                                detail = f"{conn['dialect']}"
                                if conn.get("host"):
                                    detail += f" · {conn['host']}"
                                if conn.get("database"):
                                    detail += f" / {conn['database']}"
                                ui.label(detail).classes(
                                    "text-sm text-gray-500 break-all"
                                )
                            with ui.row().classes("gap-1"):
                                ui.button(
                                    tr("connections.open_database_7051b8"),
                                    icon="folder_open",
                                    on_click=lambda c=conn: ui.navigate.to(
                                        f"/schema?connection_id={c['id']}"
                                    ),
                                ).props("color=primary")
                                ui.button(
                                    tr("connections.browse_schema_208723"),
                                    icon="account_tree",
                                    on_click=lambda c=conn: _schema_dialog(c),
                                ).props("outline size=sm")
                                icon_button(
                                    "edit",
                                    tr(
                                        "connections.edit_connection_conn_name_d512bf",
                                        conn_name=conn["name"],
                                    ),
                                    lambda c=conn: _connection_dialog(refresh, c),
                                    "flat size=sm",
                                )
                                icon_button(
                                    "delete",
                                    tr(
                                        "connections.remove_connection_conn_name_c9aa21",
                                        conn_name=conn["name"],
                                    ),
                                    lambda c=conn: confirm_remove(c),
                                    "flat color=negative size=sm",
                                )

        async def confirm_remove(conn: dict[str, Any]) -> None:
            used = _definitions_using(conn["id"])
            impact = (
                f"{used} saved definition(s) use this connection and will stop "
                "opening until they are pointed at another one."
                if used
                else tr("connections.aa16aba54f2e")
            )
            if not await confirm(
                tr(
                    "connections.remove_connection_conn_name_854941",
                    conn_name=conn["name"],
                ),
                tr(
                    "connections.impact_the_database_itself_stays_in_place_d6d2b8",
                    impact=impact,
                ),
                tr("connections.remove_connection_7312a3"),
            ):
                return
            try:
                warnings = remove_profile(state, conn["id"])
            except ProfileError as exc:
                ui.notify(str(exc), type="negative", multi_line=True)
                return
            for warning in warnings:
                ui.notify(
                    warning,
                    type="warning",
                    multi_line=True,
                    timeout=0,
                    close_button="Close",
                )
            refresh()

        refresh()
        if new:
            # Arrived from "Open another database": go straight to the dialog.
            ui.timer(0, lambda: _connection_dialog(refresh), once=True)
