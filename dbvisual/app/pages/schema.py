"""Database page: visual schema browser and editor with reviewed DDL.

Every schema change composes DDL, shows the exact SQL in a **review dialog** and
runs it only after explicit confirmation (double confirmation for destructive
operations and for SQL proposed by the AI assistant). The DDL channel is
separate from the report read-only guard.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from nicegui import run, ui

from dbvisual.app.ai.settings import get_ai_config, get_api_key
from dbvisual.app import csv_format
from dbvisual.app.csv_format import CsvFormat
from dbvisual.app.schema_service import (
    analyze_csv,
    csv_create_table_ddl,
    ensure_create_table,
    export_table_csv,
    generate_ddl_via_ai,
    insert_csv_rows,
    schema_for_ddl_prompt,
)
from dbvisual.app.sheet_service import (
    get_table,
    release_engines,
    resolve_saved_engine,
)
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state
from dbvisual.core.connections import FILE_DIALECTS
from dbvisual.core.rowstream import Cancelled, CancelToken
from dbvisual.core.introspect import (
    detect_foreign_keys,
    get_columns,
    list_tables,
)
from dbvisual.core.schema_ddl import (
    ColumnSpec,
    DDLError,
    TableSpec,
    compose_add_column,
    compose_create_table,
    compose_drop_column,
    compose_drop_table,
    execute_ddl,
    logical_types,
)


_exports: Path | None = None


def _export_dir() -> Path:
    """Folder for table exports awaiting download; removed when the app exits."""
    global _exports
    if _exports is None:
        _exports = Path(tempfile.mkdtemp(prefix="dbvisual-export-"))
        atexit.register(shutil.rmtree, _exports, ignore_errors=True)
    return _exports


def _review_and_execute(
    engine: Any,
    sql: str,
    *,
    destructive: bool,
    on_done: Callable[[], None],
    after_ddl=None,
    undo_sql: str | None = None,
    done_message: str = "DDL executed.",
    cancel: CancelToken | None = None,
) -> None:
    """Show the exact SQL and execute only after (double) confirmation.

    ``after_ddl`` runs in the same transaction (the CSV row load); ``undo_sql``
    removes the new object again on servers that cannot roll DDL back. The
    statement runs in a worker thread; with a ``cancel`` token the dialog offers
    to stop a long load, which rolls back like any other failed load.
    """
    with ui.dialog() as dialog, ui.card().classes("w-[620px] gap-3"):
        ui.label("Review and execute").classes("text-lg font-semibold")
        if destructive:
            ui.label(
                "DESTRUCTIVE operation: irreversible loss of data/structure."
            ).classes("text-red-600 font-semibold")
        ui.code(sql, language="sql").classes("w-full")
        confirm = ui.checkbox("I confirm I have read the SQL") if destructive else None

        async def execute() -> None:
            if destructive and not (confirm and confirm.value):
                ui.notify(
                    "Confirmation required for a destructive operation.", type="warning"
                )
                return
            execute_btn.disable()
            close_btn.disable()
            busy.set_visibility(True)
            stop_btn.set_visibility(cancel is not None)
            try:
                await run.io_bound(
                    lambda: execute_ddl(
                        engine, sql, after_ddl=after_ddl, undo_sql=undo_sql
                    )
                )
            except DDLError as exc:
                kept = getattr(exc, "object_kept", False)
                if cancel is not None and cancel.cancelled and not kept:
                    ui.notify("Cancelled. Nothing was created.", type="warning")
                else:
                    ui.notify(
                        str(exc),
                        type="negative",
                        multi_line=True,
                        timeout=0,
                        close_button="Close",
                    )
                # A table that could not be removed is now part of the schema.
                if kept:
                    dialog.close()
                    on_done()
                return
            finally:
                execute_btn.enable()
                close_btn.enable()
                busy.set_visibility(False)
                stop_btn.set_visibility(False)
            ui.notify(done_message, type="positive")
            dialog.close()
            on_done()

        with ui.row().classes("w-full items-center justify-end gap-2"):
            busy = ui.spinner(size="sm")
            busy.set_visibility(False)
            stop_btn = ui.button(
                "Stop", icon="stop", on_click=lambda: cancel and cancel.cancel()
            ).props("outline color=negative")
            stop_btn.set_visibility(False)
            close_btn = ui.button("Cancel", on_click=dialog.close).props("flat")
            label = "Execute (confirm)" if destructive else "Execute"
            execute_btn = ui.button(label, on_click=execute).props(
                "color=negative" if destructive else "color=primary"
            )
    dialog.open()


@ui.page("/schema")
def schema_page(connection_id: int = 0) -> None:
    """The Database tab: pick a connection, browse and edit its schema."""
    state = get_state()
    conns = state.store.list_connections()
    from dbvisual.app.app_settings import get_setting, set_setting

    requested = connection_id or get_setting("open_connection_id")
    selected_id = (
        requested
        if requested in {c["id"] for c in conns}
        else (
            conns[0]["id"]
            if len(conns) == 1 and conns[0]["dialect"] in FILE_DIALECTS
            else None
        )
    )

    with frame(active="/schema"):
        ui.label("Database (schema)").classes("text-2xl font-bold")
        ui.label(
            "The DDL is always shown and requires explicit confirmation; destructive "
            "operations require a double confirmation. A user with DDL privileges is needed."
        ).classes("text-sm text-gray-500")

        # Which database is open is always stated here; the same control
        # opens another one, and Close closes this one.
        with ui.row().classes("w-full items-end gap-2 flex-wrap"):
            conn_select = (
                ui.select(
                    {c["id"]: c["name"] for c in conns},
                    label="Open database",
                    value=selected_id,
                )
                .props('outlined options-dense behavior="menu"')
                .classes("w-96 max-w-full")
                .tooltip("The database shown below. Choose another to open it instead.")
            )
            close_button = ui.button(
                "Close", icon="close", on_click=lambda: close_database()
            ).props("outline")
            ui.button(
                "Open another database",
                icon="folder_open",
                on_click=lambda: ui.navigate.to("/connections?new=1"),
            ).props("flat").tooltip(
                "Add a database file or a server that is not in the list"
            )
        if not conns:
            conn_select.set_visibility(False)
            ui.link("Add a connection to open a database", "/connections")
        body = ui.column().classes("w-full gap-3")
        ctx: dict[str, Any] = {}
        opened: dict[str, int | None] = {"id": None}

        def close_database() -> None:
            """Close the open database: release its file and clear the page."""
            conn_select.value = None  # the change handler below does the rest
            set_setting("open_connection_id", None)

        def load() -> None:
            body.clear()
            # Leaving a database, by Close or by choosing another, releases it.
            previous, cid = opened["id"], conn_select.value
            if previous is not None and previous != cid:
                release_engines(previous)
            opened["id"] = None
            close_button.set_visibility(cid is not None)
            if cid is None:
                ctx.clear()
                if conns:
                    with body:
                        ui.label("No database is open.").classes("text-lg")
                        ui.label(
                            "Choose one under Open database. To work on a file or a "
                            "server that is not in the list, use Open another database."
                        ).classes("text-sm text-gray-600")
                return
            conn = state.store.get_connection(int(cid))

            if conn is None:
                return
            try:
                engine, metadata = resolve_saved_engine(
                    conn, state.secrets, refresh=True
                )
                tables = list_tables(metadata)
            except Exception as exc:
                with body:
                    ui.label(f"Schema error: {exc}").classes("text-red-600")
                return
            ctx.update(
                engine=engine,
                metadata=metadata,
                dialect=engine.dialect,
                conn=conn,
                tables=tables,
            )
            opened["id"] = int(cid)
            set_setting("open_connection_id", int(cid))
            _render(engine, metadata, tables)

        def refresh() -> None:
            load()

        def _render(engine: Any, metadata: Any, tables: list[str]) -> None:
            body.clear()
            with body:
                with ui.row().classes("gap-2"):
                    ui.button(
                        "Create table",
                        icon="add_box",
                        on_click=lambda: _create_table_dialog(refresh),
                    ).props("color=primary")
                    ui.button(
                        "Import CSV",
                        icon="upload_file",
                        on_click=lambda: _import_csv_dialog(refresh),
                    ).props("outline")
                    ui.button(
                        "Relationship diagram",
                        icon="account_tree",
                        on_click=lambda: _diagram_dialog(),
                    ).props("outline")
                if not tables:
                    ui.label("No tables.").classes("text-gray-500")
                for table in tables:
                    columns = get_columns(metadata, table)
                    fks = detect_foreign_keys(metadata, table)
                    with ui.expansion(table, icon="table_chart").classes("w-full"):
                        from urllib.parse import urlencode

                        url = "/sheets/0?" + urlencode(
                            {"connection_id": ctx["conn"]["id"], "table": table}
                        )
                        ui.button(
                            "View data",
                            icon="grid_on",
                            on_click=lambda url=url: ui.navigate.to(url),
                        ).props("color=primary")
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
                        for fk in fks:
                            ui.label(
                                f"FK: {fk.local_col} → {fk.remote_table}.{fk.remote_col}"
                            ).classes("text-sm font-mono")
                        with ui.row().classes("gap-2"):
                            ui.button(
                                "Add column",
                                icon="add",
                                on_click=lambda t=table: _add_column_dialog(t, refresh),
                            ).props("flat size=sm")
                            ui.button(
                                "Delete column",
                                icon="remove",
                                on_click=lambda t=table, cols=columns: (
                                    _drop_column_dialog(t, cols, refresh)
                                ),
                            ).props("flat size=sm color=negative")
                            ui.button(
                                "Export CSV",
                                icon="download",
                                on_click=lambda t=table: _export_csv(t, False),
                            ).props("flat size=sm").tooltip(
                                "Values exactly as stored, for re-import or other tools"
                            )
                            ui.button(
                                "Export for spreadsheet",
                                icon="table_view",
                                on_click=lambda t=table: _export_csv(t, True),
                            ).props("flat size=sm").tooltip(
                                "Text that Excel would run as a formula is escaped"
                            )
                            ui.button(
                                "Delete table",
                                icon="delete",
                                on_click=lambda t=table: _drop_table(t, refresh),
                            ).props("flat size=sm color=negative")

        # -- operations -----------------------------------------------------

        def _create_table_dialog(on_done: Callable[[], None]) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[680px] gap-2"):
                ui.label("Create table").classes("text-lg font-semibold")
                name = ui.input("Table name").classes("w-full")
                rows_box = ui.column().classes("w-full gap-1")
                col_rows: list[dict[str, Any]] = []

                def add_row(cname: str = "", ctype: str = "text") -> None:
                    with rows_box:
                        with ui.row().classes("items-center gap-2") as row:
                            n = ui.input("Column", value=cname).classes("w-40")
                            t = ui.select(logical_types(), value=ctype).classes("w-32")
                            pk = ui.checkbox("PK")
                            nn = ui.checkbox("NOT NULL")
                            entry = {"n": n, "t": t, "pk": pk, "nn": nn, "row": row}
                            ui.button(
                                icon="close", on_click=lambda e=entry: _remove(e)
                            ).props("flat dense")
                            col_rows.append(entry)

                def _remove(entry: dict[str, Any]) -> None:
                    rows_box.remove(entry["row"])
                    col_rows.remove(entry)

                add_row("id", "integer")
                ui.button("Add column", icon="add", on_click=lambda: add_row()).props(
                    "flat size=sm"
                )

                def compose_and_review() -> None:
                    specs = [
                        ColumnSpec(
                            name=e["n"].value,
                            type=e["t"].value,
                            primary_key=bool(e["pk"].value),
                            nullable=not e["nn"].value,
                        )
                        for e in col_rows
                        if e["n"].value
                    ]
                    if not name.value or not specs:
                        ui.notify(
                            "Name and at least one column are required.", type="warning"
                        )
                        return
                    sql = compose_create_table(dialect, TableSpec(name.value, specs))
                    dlg.close()
                    _review_and_execute(engine, sql, destructive=False, on_done=on_done)

                with ui.row().classes("w-full justify-between"):
                    ui.button(
                        "Generate with AI",
                        icon="auto_awesome",
                        on_click=lambda: _ai_ddl(name, on_done, dlg),
                    ).props("outline")
                    with ui.row().classes("gap-2"):
                        ui.button("Review DDL", on_click=compose_and_review).props(
                            "color=primary"
                        )
                        ui.button("Cancel", on_click=dlg.close).props("flat")
            dlg.open()

        def _ai_ddl(name_input: Any, on_done: Callable[[], None], parent: Any) -> None:
            cfg = get_ai_config()
            key = get_api_key(state.secrets, cfg.provider)
            if not cfg.enabled or not key:
                ui.notify(
                    "AI assistant disabled or without API key (Settings).",
                    type="warning",
                )
                return
            with ui.dialog() as dlg, ui.card().classes("w-[560px] gap-2"):
                ui.label("Generate DDL with AI").classes("text-lg font-semibold")
                ui.label(
                    "Sent to the chosen cloud provider: your description, plus the "
                    "names of this database's tables and of their primary-key "
                    "columns (so the new table can reference them). No row data "
                    "is sent. Only a single CREATE TABLE is accepted back."
                ).classes("text-xs text-amber-700")
                prompt = ui.textarea("Describe the table").classes("w-full")

                async def go() -> None:
                    engine, metadata = ctx["engine"], ctx["metadata"]
                    dialect = ctx["dialect"].name
                    waiting.set_visibility(True)
                    try:
                        # The provider call can take many seconds: keep it off
                        # the UI thread.
                        sql = await run.io_bound(
                            generate_ddl_via_ai,
                            cfg.provider,
                            key,
                            cfg.model,
                            prompt.value or "",
                            schema_for_ddl_prompt(metadata),
                            dialect,
                        )
                        if sql is None:  # application shutting down
                            return
                        ensure_create_table(
                            sql, "sqlite" if dialect == "sqlcipher" else dialect
                        )
                    except ValueError as exc:
                        ui.notify(str(exc), type="warning")
                        return
                    except Exception as exc:
                        ui.notify(f"AI error: {exc}", type="negative")
                        return
                    finally:
                        waiting.set_visibility(False)
                    dlg.close()
                    parent.close()
                    _review_and_execute(engine, sql, destructive=True, on_done=on_done)

                with ui.row().classes("w-full items-center justify-end gap-2"):
                    waiting = ui.spinner(size="sm")
                    waiting.set_visibility(False)
                    ui.button("Cancel", on_click=dlg.close).props("flat")
                    ui.button("Generate", on_click=go).props("color=primary")
            dlg.open()

        def _add_column_dialog(table: str, on_done: Callable[[], None]) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[480px] gap-2"):
                ui.label(f"Add column — {table}").classes("text-lg font-semibold")
                cname = ui.input("Column name").classes("w-full")
                ctype = ui.select(logical_types(), value="text").classes("w-full")
                nn = ui.checkbox("NOT NULL")

                def go() -> None:
                    if not cname.value:
                        return
                    sql = compose_add_column(
                        dialect,
                        table,
                        ColumnSpec(cname.value, ctype.value, nullable=not nn.value),
                    )
                    dlg.close()
                    _review_and_execute(engine, sql, destructive=False, on_done=on_done)

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Review DDL", on_click=go).props("color=primary")
                    ui.button("Cancel", on_click=dlg.close).props("flat")
            dlg.open()

        def _drop_column_dialog(table: str, columns: Any, on_done) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[420px] gap-2"):
                ui.label(f"Delete column — {table}").classes("text-lg font-semibold")
                col = ui.select([c.name for c in columns], label="Column").classes(
                    "w-full"
                )

                def go() -> None:
                    if not col.value:
                        return
                    sql = compose_drop_column(dialect, table, col.value)
                    dlg.close()
                    _review_and_execute(engine, sql, destructive=True, on_done=on_done)

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Review DDL", on_click=go).props("color=negative")
                    ui.button("Cancel", on_click=dlg.close).props("flat")
            dlg.open()

        def _drop_table(table: str, on_done) -> None:
            sql = compose_drop_table(ctx["dialect"], table)
            _review_and_execute(ctx["engine"], sql, destructive=True, on_done=on_done)

        async def _export_csv(table: str, for_spreadsheet: bool) -> None:
            """Ask for the format of the file, write it batch by batch, download it."""
            fmt = await _ask_export_format(table, for_spreadsheet)
            if fmt is None:
                return
            tbl = get_table(ctx["metadata"], table)
            token = CancelToken()
            target = Path(tempfile.mkdtemp(dir=_export_dir())) / f"{table}.csv"
            with ui.dialog().props("persistent") as progress, ui.card():
                with ui.row().classes("items-center gap-3"):
                    ui.spinner(size="sm")
                    ui.label(f"Exporting {table}…")
                ui.button("Stop", icon="stop", on_click=token.cancel).props(
                    "outline color=negative"
                )
            progress.open()
            try:
                count = await run.io_bound(
                    lambda: export_table_csv(
                        ctx["engine"],
                        tbl,
                        target,
                        for_spreadsheet=for_spreadsheet,
                        cancel=token,
                        fmt=fmt,
                    )
                )
            except Cancelled:
                ui.notify("Export cancelled.", type="warning")
                return
            except Exception as exc:
                ui.notify(f"Export failed: {exc}", type="negative")
                return
            finally:
                progress.close()
                progress.delete()
            if count is None:  # application shutting down
                return
            ui.download(target, f"{table}.csv")
            ui.notify(f"{count:,} rows exported.", type="positive")

        def _format_controls(
            start: CsvFormat, on_change=None
        ) -> Callable[[], CsvFormat]:
            """Selects for delimiter, decimal separator, dates and times.

            Returns a function that reads the chosen format (raising
            ``ValueError`` for a combination that cannot be: a comma as both).
            """
            with ui.row().classes("w-full gap-2 flex-wrap"):
                selects = {
                    "delimiter": ui.select(
                        csv_format.DELIMITERS,
                        value=start.delimiter,
                        label="Column delimiter",
                    ),
                    "decimal": ui.select(
                        csv_format.DECIMALS,
                        value=start.decimal,
                        label="Decimal separator",
                    ),
                    "date": ui.select(
                        csv_format.DATES, value=start.date, label="Dates"
                    ),
                    "time": ui.select(
                        csv_format.TIMES, value=start.time, label="Times"
                    ),
                }
            for name, select in selects.items():
                select.props("dense outlined options-dense").classes("w-56 max-w-full")
                if on_change is not None:
                    select.on_value_change(lambda _e: on_change())

            def chosen() -> CsvFormat:
                return CsvFormat(
                    **{name: select.value for name, select in selects.items()}
                )

            def show(fmt: CsvFormat) -> None:
                for name, select in selects.items():
                    select.set_value(getattr(fmt, name))

            chosen.show = show  # type: ignore[attr-defined]
            return chosen

        async def _ask_export_format(
            table: str, for_spreadsheet: bool
        ) -> CsvFormat | None:
            """The format of an exported file; the application's own by default."""
            with ui.dialog() as dialog, ui.card().classes("w-[560px] max-w-full gap-2"):
                ui.label(
                    f"Export {table}"
                    + (" for a spreadsheet" if for_spreadsheet else "")
                ).classes("text-lg font-semibold")
                ui.label(
                    "The file is written in DBVisual's own format unless you choose "
                    "another: comma between columns, point as decimal separator, "
                    "dates as 2026-12-31. Choose the format of the program that "
                    "will read the file."
                ).classes("text-sm text-gray-600")
                chosen = _format_controls(csv_format.DEFAULT)
                problem = (
                    ui.label("").props('role="alert"').classes("text-sm text-red-700")
                )

                def accept() -> None:
                    try:
                        dialog.submit(chosen())
                    except ValueError as exc:
                        problem.set_text(str(exc))

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Cancel", on_click=lambda: dialog.submit(None)).props(
                        "flat"
                    )
                    ui.button("Export", icon="download", on_click=accept).props(
                        "color=primary"
                    )
            answer = await dialog
            dialog.delete()
            return answer

        def _import_csv_dialog(on_done) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            no_key = "No key (browse only)"
            with ui.dialog() as dlg, ui.card().classes("w-[860px] max-w-full gap-2"):
                ui.label("Import CSV").classes("text-lg font-semibold")
                ui.label(
                    "Creates a new table from a UTF-8 CSV with a header row. Each "
                    "column gets the type all its values can be read as: whole "
                    "number, decimal number, date, time, otherwise text. Check the "
                    "preview before you continue."
                ).classes("text-sm text-gray-600")
                tname = ui.input("New table name").classes("w-full")
                holder: dict[str, str] = {}
                plans: dict[str, Any] = {}  # the current analysis of the uploaded text
                generation = 0
                upload_generation = 0

                def request_key():
                    return (
                        holder.get("text"),
                        chosen(),
                        frozenset(as_text.value or []),
                    )

                async def analyse() -> None:
                    """Read the file again with the options chosen; show the result."""
                    nonlocal generation
                    generation += 1
                    ticket = generation
                    plans.clear()
                    review.disable()
                    preview.clear()
                    text = holder.get("text")
                    if text is None:
                        return
                    try:
                        fmt = chosen()
                        key = request_key()
                        # Streaming passes, off the UI thread for large files.
                        plan = await run.io_bound(
                            analyze_csv,
                            text,
                            None,
                            fmt,
                            frozenset(as_text.value or []),
                            dialect.name,
                        )
                    except ValueError as exc:
                        if ticket != generation:
                            return
                        problem.set_text(str(exc))
                        preview.clear()
                        key_select.set_options([no_key], value=no_key)
                        return
                    if plan is None or ticket != generation or key != request_key():
                        return
                    problem.set_text("")
                    plans[key] = plan
                    review.enable()
                    kept = [name for name in as_text.value or [] if name in plan.header]
                    as_text.set_options(plan.header, value=kept)
                    candidates = plan.key_candidates
                    # Prefer a key so the table can be edited right away.
                    wanted = key_select.value
                    key_select.set_options(
                        [no_key, *candidates],
                        value=wanted
                        if wanted in candidates
                        else (candidates[0] if candidates else no_key),
                    )
                    key_note.set_text(
                        f"{plan.row_count:,} rows. "
                        + (
                            "Pick the column that identifies a row."
                            if candidates
                            else "No column has a distinct value on every row, so "
                            "the table can be browsed but not edited in a sheet."
                        )
                    )
                    preview.clear()
                    with preview:
                        ui.table(
                            columns=[
                                {"name": n, "label": label, "field": n, "align": "left"}
                                for n, label in (
                                    ("name", "Column"),
                                    ("type", "Will be stored as"),
                                    ("written", "As written in the file"),
                                    ("read", "As it will be stored"),
                                )
                            ],
                            rows=[
                                {
                                    "name": line["name"],
                                    "type": csv_format.TYPE_LABELS[line["type"]],
                                    "written": " | ".join(
                                        raw or "(empty)"
                                        for raw, _value in line["values"]
                                    ),
                                    "read": " | ".join(
                                        "(empty)"
                                        if value is None
                                        else csv_format.app_text(value)
                                        for _raw, value in line["values"]
                                    ),
                                }
                                for line in plan.preview()
                            ],
                        ).props("dense flat bordered wrap-cells").classes("w-full")

                async def _on_upload(e: Any) -> None:
                    nonlocal upload_generation, generation
                    upload_generation += 1
                    upload_ticket = upload_generation
                    generation += 1
                    review.disable()
                    holder.clear()
                    plans.clear()
                    try:
                        text = await e.file.text(encoding="utf-8-sig")
                    except UnicodeError:
                        if upload_ticket != upload_generation:
                            return
                        ui.notify("Use a UTF-8 encoded CSV file.", type="warning")
                        return
                    if upload_ticket != upload_generation:
                        return
                    holder["text"] = text
                    as_text.set_options([], value=[])
                    # Each file starts from what it seems to use; the application's
                    # own format when nothing says otherwise.
                    chosen.show(csv_format.suggest_format(text))
                    await analyse()

                ui.upload(on_upload=_on_upload, auto_upload=True).classes("w-full")
                ui.label("How the file is written").classes("text-sm font-semibold")
                chosen = _format_controls(csv_format.DEFAULT, lambda: analyse())
                as_text = (
                    ui.select([], label="Keep as text", multiple=True)
                    .props("dense outlined use-chips options-dense")
                    .classes("w-full")
                    .tooltip("Columns to store exactly as written, such as codes")
                )
                as_text.on_value_change(lambda _e: analyse())
                problem = (
                    ui.label("").props('role="alert"').classes("text-sm text-red-700")
                )
                preview = ui.column().classes("w-full")
                key_select = ui.select(
                    [no_key], value=no_key, label="Primary key"
                ).classes("w-full")
                key_note = ui.label(
                    "A primary key lets sheets and forms edit and page the rows."
                ).classes("text-sm text-gray-600")

                def go() -> None:
                    if not tname.value or "text" not in holder:
                        ui.notify("Table name and CSV are required.", type="warning")
                        return
                    table_name, csv_text = tname.value, holder["text"]
                    key = None if key_select.value == no_key else key_select.value
                    try:
                        plan = plans.get(request_key())
                    except ValueError:
                        plan = None
                    if plan is None:
                        ui.notify(
                            "The file cannot be read with these options. See the "
                            "message above the preview.",
                            type="warning",
                        )
                        return
                    try:
                        sql, _ = csv_create_table_ddl(
                            dialect, table_name, csv_text, primary_key=key, plan=plan
                        )
                    except ValueError as exc:
                        ui.notify(str(exc), type="warning")
                        return
                    dlg.close()
                    token = CancelToken()
                    _review_and_execute(
                        engine,
                        sql,
                        destructive=False,
                        on_done=on_done,
                        cancel=token,
                        after_ddl=lambda conn: insert_csv_rows(
                            conn, table_name, csv_text, plan=plan, cancel=token
                        ),
                        # Only ever drops the table this import has just created.
                        undo_sql=compose_drop_table(dialect, table_name),
                        done_message=f"Table {table_name} created and loaded.",
                    )

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Cancel", on_click=dlg.close).props("flat")
                    review = ui.button("Review DDL", on_click=go).props("color=primary")
                    review.disable()
            dlg.open()

        def _diagram_dialog() -> None:
            metadata, tables = ctx["metadata"], ctx["tables"]
            # Mermaid node ids must be plain identifiers; the real table names
            # (which may contain spaces or punctuation) go in quoted labels.
            ids = {t: f"t{n}" for n, t in enumerate(tables)}
            edges = sorted(
                {
                    (t, fk.remote_table)
                    for t in tables
                    for fk in detect_foreign_keys(metadata, t)
                    if fk.remote_table in ids
                }
            )
            linked = {name for edge in edges for name in edge}

            def label(name: str) -> str:
                return name.replace('"', "#quot;")

            lines = ["graph LR"]
            lines += [f'  {ids[t]}["{label(t)}"]' for t in tables if t in linked]
            lines += [f"  {ids[a]} --> {ids[b]}" for a, b in edges]
            diagram = "\n".join(lines)
            with ui.dialog() as dlg, ui.card().classes("w-[640px] gap-2"):
                ui.label("Relationship diagram").classes("text-lg font-semibold")
                if edges:
                    ui.mermaid(diagram)
                else:
                    ui.label("No foreign keys are declared between these tables.")
                ui.button("Close", on_click=dlg.close).props("flat")
            dlg.open()

        conn_select.on_value_change(lambda _e: load())
        load()  # also with nothing open: the page then says so
