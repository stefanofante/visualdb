"""Connections page: list, create, edit, test, remove, and browse schema.

A saved connection has two parts: a row in the metadata store (type, address,
file path, user, driver options) and, in the secret store, its password and the
passphrase of an encrypted file. The two stores cannot share a transaction, so
saving writes the row first and removes it again if a secret cannot be stored;
removing deletes the row first and then the secrets.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from nicegui import app, ui
from platformdirs import user_documents_path
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from dbvisual.app.components.common import confirm, icon_button
from dbvisual.app.components.database_picker import choose_database_file
from dbvisual.app.database_files import create_database_file, existing_database_path
from dbvisual.app.identity import get_identity, set_identity
from dbvisual.app.rls import RLS_ROLE_NOTE
from dbvisual.app.sheet_service import clear_engine_cache, config_from_connection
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
            raise ValueError(f"Write driver options as key=value (found: {line!r}).")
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


def _enc_secret_key(connection_id: int) -> str:
    """SecretStore key holding a connection's file encryption passphrase."""
    return f"enckey:{connection_id}"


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
        ui.label("Create database").classes("text-lg font-semibold")
        dialect = ui.select(
            {"sqlite": "SQLite", "duckdb": "DuckDB"},
            value="sqlite",
            label="Database type",
        ).classes("w-full")
        filename = ui.input("File name", placeholder="Practice").classes("w-full")
        folder = ui.input(
            "Folder", value=str(documents if documents.is_dir() else Path.home())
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

            ui.button("Choose folder", icon="folder_open", on_click=browse).props(
                "outline"
            )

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
                    f"Database created at {path}. The connection could not be saved: {exc}. "
                    "Use New connection to open this file."
                )
                return
            dialog.close()
            on_saved()
            ui.notify(f"Database created: {path.name}", type="positive")

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Create", on_click=create).props("color=primary")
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
        ui.label("Edit connection" if editing else "New connection").classes(
            "text-lg font-semibold"
        )
        fields["dialect"] = ui.select(
            {v: k for k, v in _DIALECTS.items()},
            label="Database type",
            value=saved.get("dialect", "sqlite"),
        ).classes("w-full")
        if editing:
            fields["dialect"].disable()
        fields["name"] = ui.input(
            "Connection name", value=saved.get("name", "")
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
                "Database file", value=saved.get("database", "") if local_saved else ""
            ).classes("min-w-0 grow")
            browse_button = ui.button(
                "Browse…", icon="folder_open", on_click=browse
            ).props("outline no-caps")
        fields["host"] = ui.input("Host", value=saved.get("host") or "").classes(
            "w-full"
        )
        fields["port"] = ui.number(
            "Port", value=saved.get("port"), format="%d"
        ).classes("w-full")
        fields["database"] = ui.input(
            "Database name", value="" if local_saved else saved.get("database") or ""
        ).classes("w-full")
        fields["username"] = ui.input(
            "Username", value=saved.get("username") or ""
        ).classes("w-full")
        keep = " (leave empty to keep the stored one)" if editing else ""
        fields["password"] = ui.input("Password" + keep, password=True).classes(
            "w-full"
        )
        fields["passphrase"] = ui.input("File passphrase", password=True).classes(
            "w-full"
        )
        fields["options"] = (
            ui.textarea(
                "Driver options (optional, one key=value per line)",
                value="\n".join(
                    f"{k}={v}" for k, v in (saved.get("options") or {}).items()
                ),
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
            }
            if dialect == "sqlcipher" and not data["passphrase"]:
                raise ValueError("Enter the passphrase for this encrypted SQLite file.")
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
                result.set_text("Connection succeeded.")
                result.classes(replace="text-sm text-green-700")
            else:
                report_error(f"Connection failed. {problem}")

        def store_secrets(conn_id: int, data: dict[str, Any], password) -> None:
            if password:
                state.secrets.save_password(conn_id, password)
            if data.get("passphrase") and data["dialect"] in _ENCRYPTED_DIALECTS:
                state.secrets.set_secret(_enc_secret_key(conn_id), data["passphrase"])

        def on_save() -> None:
            try:
                data, password = collect()
                if not data["name"]:
                    raise ValueError("Enter a name for this connection.")
                values = dict(
                    name=data["name"],
                    host=data["host"] or None,
                    port=int(data["port"]) if data["port"] else None,
                    database=data["database"] or None,
                    username=data["username"] or None,
                )
                if editing:
                    conn_id = saved["id"]
                    state.store.update_connection(
                        conn_id, options=data["options"], **values
                    )
                else:
                    conn_id = state.store.create_connection(
                        dialect=data["dialect"], options=data["options"], **values
                    )
            except IntegrityError:
                report_error(
                    "That connection name is already in use. Choose another name."
                )
                return
            except (ValueError, OSError, SQLAlchemyError) as exc:
                report_error(str(exc))
                return
            try:
                store_secrets(conn_id, data, password)
            except Exception as exc:
                # The keychain refused (locked, denied, unavailable). A new
                # connection without its password would only fail later with a
                # confusing login error, so take it back and say why.
                logger.exception("Could not store connection secrets")
                if not editing:
                    state.store.delete_connection(conn_id)
                report_error(
                    "The password could not be stored in the system keychain "
                    f"({type(exc).__name__}). "
                    + (
                        "The other changes were saved."
                        if editing
                        else "The connection was not saved."
                    )
                )
                return
            clear_engine_cache()
            dialog.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Test", on_click=on_test).props("outline")
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Save", on_click=on_save).props("color=primary")

    dialog.open()


def _schema_dialog(connection: dict[str, Any]) -> None:
    """Connect using ``connection`` and show tables, columns and FKs."""
    state = get_state()
    password = state.secrets.get_password(connection["id"])
    encryption_key = state.secrets.get_secret(_enc_secret_key(connection["id"]))
    with ui.dialog() as dialog, ui.card().classes("w-[720px] h-[560px] gap-3"):
        ui.label(f"Schema — {connection['name']}").classes("text-lg font-semibold")
        body = ui.column().classes("w-full grow overflow-auto")

        try:
            config = config_from_connection(
                connection, password, encryption_key=encryption_key
            )
            engine = build_engine(config)
            try:
                metadata = reflect_schema(engine)
                tables = list_tables(metadata)
            finally:
                engine.dispose()
        except Exception as exc:
            with body:
                ui.label(f"Unable to read the schema: {exc}").classes("text-red-600")
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=dialog.close).props("flat")
            dialog.open()
            return

        with body:
            if not tables:
                ui.label(
                    "No tables found. Open Database to create a table or import a CSV."
                )
            for table in tables:
                columns = get_columns(metadata, table)
                fks = detect_foreign_keys(metadata, table)
                with ui.expansion(table, icon="table_chart").classes("w-full"):
                    ui.aggrid(
                        {
                            "columnDefs": [
                                {"headerName": "Column", "field": "name"},
                                {"headerName": "Type", "field": "type"},
                                {"headerName": "Nullable", "field": "nullable"},
                                {"headerName": "PK", "field": "pk"},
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
                        ui.label("Foreign keys").classes("text-sm font-semibold mt-2")
                        for fk in fks:
                            ui.label(
                                f"{fk.local_col} → {fk.remote_table}.{fk.remote_col}"
                            ).classes("text-sm font-mono")

        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat")

    dialog.open()


@ui.page("/")
def index() -> None:
    """Redirect the root to the connections page."""
    ui.navigate.to("/connections")


@ui.page("/connections")
def connections_page() -> None:
    """Render the saved-connections list with actions."""
    state = get_state()

    with frame(active="/connections"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Connections").classes("text-2xl font-bold")
            with ui.row().classes("items-center gap-2"):
                ui.button(
                    "Create database",
                    icon="create_new_folder",
                    on_click=lambda: _create_database_dialog(refresh),
                ).props("outline")
                ui.button(
                    "New connection",
                    icon="add",
                    on_click=lambda: _connection_dialog(refresh),
                ).props("color=primary")

        container = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            container.clear()
            rows = state.store.list_connections()
            with container:
                if not rows:
                    ui.label("No saved connections.").classes("text-gray-500")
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
                                    "Browse schema",
                                    icon="account_tree",
                                    on_click=lambda c=conn: _schema_dialog(c),
                                ).props("outline size=sm")
                                icon_button(
                                    "edit",
                                    f"Edit connection {conn['name']}",
                                    lambda c=conn: _connection_dialog(refresh, c),
                                    "flat size=sm",
                                )
                                icon_button(
                                    "delete",
                                    f"Remove connection {conn['name']}",
                                    lambda c=conn: confirm_remove(c),
                                    "flat color=negative size=sm",
                                )

        async def confirm_remove(conn: dict[str, Any]) -> None:
            used = _definitions_using(conn["id"])
            impact = (
                f"{used} saved definition(s) use this connection and will stop "
                "opening until they are pointed at another one."
                if used
                else "No saved definition uses this connection."
            )
            if not await confirm(
                f"Remove connection “{conn['name']}”?",
                f"{impact} The database itself stays in place.",
                "Remove connection",
            ):
                return
            # Row first: if the keychain then refuses, what is left behind is an
            # unused secret, not a listed connection that lost its password.
            state.store.delete_connection(conn["id"])
            try:
                state.secrets.delete_password(conn["id"])
                state.secrets.delete_secret(_enc_secret_key(conn["id"]))
            except Exception:
                logger.exception("Could not remove the secrets of a deleted connection")
                ui.notify(
                    "Connection removed. Its stored password could not be deleted "
                    "from the system keychain.",
                    type="warning",
                )
            clear_engine_cache()
            refresh()

        refresh()

        with ui.expansion("PostgreSQL identity", icon="badge").classes("w-full"):
            with ui.row().classes("w-full items-center gap-2"):
                email = ui.input(
                    "Current identity (email for PostgreSQL RLS)",
                    value=get_identity(),
                ).classes("grow")

                def _save_identity() -> None:
                    set_identity(email.value or "")
                    ui.notify(
                        "Identity updated. Reopen any RLS sheet or form that is "
                        "already open.",
                        type="positive",
                    )

                ui.button("Save identity", on_click=_save_identity).props("outline")
            ui.label(RLS_ROLE_NOTE).classes("text-xs text-amber-700")
