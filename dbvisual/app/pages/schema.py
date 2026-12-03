"""Database page: visual schema browser and editor with reviewed DDL.

Every schema change composes DDL, shows the exact SQL in a **review dialog** and
runs it only after explicit confirmation (double confirmation for destructive
operations and for SQL proposed by the AI assistant). The DDL channel is
separate from the report read-only guard.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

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
        ui.label(tr("schema.review_and_execute_db72f3")).classes(
            "text-lg font-semibold"
        )
        if destructive:
            ui.label(
                tr(
                    "schema.destructive_operation_irreversible_loss_of_data_structu_9b3ecd"
                )
            ).classes("text-red-600 font-semibold")
        ui.code(sql, language="sql").classes("w-full")
        confirm = (
            ui.checkbox(tr("schema.i_confirm_i_have_read_the_sql_a33c68"))
            if destructive
            else None
        )

        async def execute() -> None:
            if destructive and not (confirm and confirm.value):
                ui.notify(
                    tr(
                        "schema.confirmation_required_for_a_destructive_operation_e89f08"
                    ),
                    type="warning",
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
                    ui.notify(
                        tr("schema.cancelled_nothing_was_created_b654e3"),
                        type="warning",
                    )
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
                tr("schema.stop_9e2534"),
                icon="stop",
                on_click=lambda: cancel and cancel.cancel(),
            ).props("outline color=negative")
            stop_btn.set_visibility(False)
            close_btn = ui.button(tr("common.cancel"), on_click=dialog.close).props(
                "flat"
            )
            label = "Execute (confirm)" if destructive else "Execute"
            execute_btn = ui.button(label, on_click=execute).props(
                "color=negative" if destructive else "color=primary"
            )
    dialog.open()


@ui.page("/schema")
def schema_page(connection_id: int = 0, demo: bool = False) -> None:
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

    demo_option = -1

    def database_options():
        return {
            **{c["id"]: c["name"] for c in conns},
            demo_option: tr("database.open_demo"),
        }

    with frame(active="/schema"):
        ui.label(tr("schema.database_schema_942d48")).classes("text-2xl font-bold")
        ui.label(tr("schema.the_ddl_is_always_shown_and_requires_54d868")).classes(
            "text-sm text-gray-500"
        )

        # Which database is open is always stated here; the same control
        # opens another one, and Close closes this one.
        with ui.row().classes("w-full items-end gap-2 flex-wrap"):
            conn_select = (
                ui.select(
                    database_options(),
                    label=tr("connections.open_database_7051b8"),
                    value=selected_id,
                )
                .props('outlined options-dense behavior="menu"')
                .classes("w-96 max-w-full")
                .tooltip(tr("schema.the_database_shown_below_choose_another_to_844038"))
            )
            close_button = ui.button(
                tr("analysis_view.close_bbfa77"),
                icon="close",
                on_click=lambda: close_database(),
            ).props("outline")
            ui.button(
                tr("schema.open_another_database_2fc078"),
                icon="folder_open",
                on_click=lambda: ui.navigate.to("/connections?new=1"),
            ).props("flat").tooltip(tr("schema.add_a_database_file_or_a_server_b67b4a"))
        if not conns:
            ui.link(
                tr("schema.add_a_connection_to_open_a_database_8120e1"), "/connections"
            )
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
                        ui.label(tr("schema.no_database_is_open_6b4843")).classes(
                            "text-lg"
                        )
                        ui.label(
                            tr("schema.choose_one_under_open_database_to_work_12a861")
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
                    ui.label(tr("schema.schema_error_exc_9689d1", exc=exc)).classes(
                        "text-red-600"
                    )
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
                        tr("schema.create_table_7d090c"),
                        icon="add_box",
                        on_click=lambda: _create_table_dialog(refresh),
                    ).props("color=primary")
                    ui.button(
                        tr("schema.import_csv_eeec98"),
                        icon="upload_file",
                        on_click=lambda: _import_csv_dialog(refresh),
                    ).props("outline")
                    ui.button(
                        tr("schema.relationship_diagram_686662"),
                        icon="account_tree",
                        on_click=lambda: _diagram_dialog(),
                    ).props("outline")
                if not tables:
                    ui.label(tr("schema.no_tables_24a979")).classes("text-gray-500")
                for table in tables:
                    columns = get_columns(metadata, table)
                    fks = detect_foreign_keys(metadata, table)
                    with ui.expansion(table, icon="table_chart").classes("w-full"):
                        from urllib.parse import urlencode

                        url = "/sheets/0?" + urlencode(
                            {"connection_id": ctx["conn"]["id"], "table": table}
                        )
                        ui.button(
                            tr("schema.view_data_9a8de9"),
                            icon="grid_on",
                            on_click=lambda url=url: ui.navigate.to(url),
                        ).props("color=primary")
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
                        for fk in fks:
                            ui.label(
                                tr(
                                    "schema.fk_fk_local_col_fk_remote_table_a2150f",
                                    fk_local_col=fk.local_col,
                                    fk_remote_table=fk.remote_table,
                                    fk_remote_col=fk.remote_col,
                                )
                            ).classes("text-sm font-mono")
                        with ui.row().classes("gap-2"):
                            ui.button(
                                tr("schema.add_column_e77ea6"),
                                icon="add",
                                on_click=lambda t=table: _add_column_dialog(t, refresh),
                            ).props("flat size=sm")
                            ui.button(
                                tr("schema.delete_column_a79f24"),
                                icon="remove",
                                on_click=lambda t=table, cols=columns: (
                                    _drop_column_dialog(t, cols, refresh)
                                ),
                            ).props("flat size=sm color=negative")
                            ui.button(
                                tr("reports.export_csv_5755f9"),
                                icon="download",
                                on_click=lambda t=table: _export_csv(t, False),
                            ).props("flat size=sm").tooltip(
                                tr(
                                    "schema.values_exactly_as_stored_for_re_import_2ff715"
                                )
                            )
                            ui.button(
                                tr("schema.export_for_spreadsheet_e8763a"),
                                icon="table_view",
                                on_click=lambda t=table: _export_csv(t, True),
                            ).props("flat size=sm").tooltip(
                                tr("schema.text_that_excel_would_run_as_a_4c7c2b")
                            )
                            ui.button(
                                tr("schema.delete_table_f62d29"),
                                icon="delete",
                                on_click=lambda t=table: _drop_table(t, refresh),
                            ).props("flat size=sm color=negative")

        # -- operations -----------------------------------------------------

        def _create_table_dialog(on_done: Callable[[], None]) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[680px] gap-2"):
                ui.label(tr("schema.create_table_7d090c")).classes(
                    "text-lg font-semibold"
                )
                name = ui.input(tr("schema.table_name_92db13")).classes("w-full")
                rows_box = ui.column().classes("w-full gap-1")
                col_rows: list[dict[str, Any]] = []

                def add_row(cname: str = "", ctype: str = "text") -> None:
                    with rows_box:
                        with ui.row().classes("items-center gap-2") as row:
                            n = ui.input(
                                tr("connections.column_65ba00"), value=cname
                            ).classes("w-40")
                            t = ui.select(logical_types(), value=ctype).classes("w-32")
                            pk = ui.checkbox(tr("connections.pk_e14e74"))
                            nn = ui.checkbox(tr("schema.not_null_bb783b"))
                            entry = {"n": n, "t": t, "pk": pk, "nn": nn, "row": row}
                            ui.button(
                                icon="close", on_click=lambda e=entry: _remove(e)
                            ).props("flat dense")
                            col_rows.append(entry)

                def _remove(entry: dict[str, Any]) -> None:
                    rows_box.remove(entry["row"])
                    col_rows.remove(entry)

                add_row("id", "integer")
                ui.button(
                    tr("schema.add_column_e77ea6"),
                    icon="add",
                    on_click=lambda: add_row(),
                ).props("flat size=sm")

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
                            tr("schema.name_and_at_least_one_column_are_b2b8b5"),
                            type="warning",
                        )
                        return
                    sql = compose_create_table(dialect, TableSpec(name.value, specs))
                    dlg.close()
                    _review_and_execute(engine, sql, destructive=False, on_done=on_done)

                with ui.row().classes("w-full justify-between"):
                    ui.button(
                        tr("reports.generate_with_ai_d517b5"),
                        icon="auto_awesome",
                        on_click=lambda: _ai_ddl(name, on_done, dlg),
                    ).props("outline")
                    with ui.row().classes("gap-2"):
                        ui.button(
                            tr("schema.review_ddl_d27125"), on_click=compose_and_review
                        ).props("color=primary")
                        ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
            dlg.open()

        def _ai_ddl(name_input: Any, on_done: Callable[[], None], parent: Any) -> None:
            cfg = get_ai_config()
            key = get_api_key(state.secrets, cfg.provider)
            if not cfg.enabled or not key:
                ui.notify(
                    tr("schema.ai_assistant_disabled_or_without_api_key_e65b29"),
                    type="warning",
                )
                return
            with ui.dialog() as dlg, ui.card().classes("w-[560px] gap-2"):
                ui.label(tr("schema.generate_ddl_with_ai_cf111f")).classes(
                    "text-lg font-semibold"
                )
                ui.label(
                    tr("schema.sent_to_the_chosen_cloud_provider_your_7c0b77")
                ).classes("text-xs text-amber-700")
                prompt = ui.textarea(tr("schema.describe_the_table_eb92d7")).classes(
                    "w-full"
                )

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
                        ui.notify(
                            tr("schema.ai_error_exc_a78004", exc=exc), type="negative"
                        )
                        return
                    finally:
                        waiting.set_visibility(False)
                    dlg.close()
                    parent.close()
                    _review_and_execute(engine, sql, destructive=True, on_done=on_done)

                with ui.row().classes("w-full items-center justify-end gap-2"):
                    waiting = ui.spinner(size="sm")
                    waiting.set_visibility(False)
                    ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
                    ui.button(tr("ui.generate_fc45f9"), on_click=go).props(
                        "color=primary"
                    )
            dlg.open()

        def _add_column_dialog(table: str, on_done: Callable[[], None]) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[480px] gap-2"):
                ui.label(tr("schema.add_column_table_29cc3b", table=table)).classes(
                    "text-lg font-semibold"
                )
                cname = ui.input(tr("schema.column_name_becd6d")).classes("w-full")
                ctype = ui.select(logical_types(), value="text").classes("w-full")
                nn = ui.checkbox(tr("schema.not_null_bb783b"))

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
                    ui.button(tr("schema.review_ddl_d27125"), on_click=go).props(
                        "color=primary"
                    )
                    ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
            dlg.open()

        def _drop_column_dialog(table: str, columns: Any, on_done) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            with ui.dialog() as dlg, ui.card().classes("w-[420px] gap-2"):
                ui.label(tr("schema.delete_column_table_00a8cf", table=table)).classes(
                    "text-lg font-semibold"
                )
                col = ui.select(
                    [c.name for c in columns], label=tr("connections.column_65ba00")
                ).classes("w-full")

                def go() -> None:
                    if not col.value:
                        return
                    sql = compose_drop_column(dialect, table, col.value)
                    dlg.close()
                    _review_and_execute(engine, sql, destructive=True, on_done=on_done)

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button(tr("schema.review_ddl_d27125"), on_click=go).props(
                        "color=negative"
                    )
                    ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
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
                    ui.label(tr("schema.exporting_table_c53902", table=table))
                ui.button(
                    tr("schema.stop_9e2534"), icon="stop", on_click=token.cancel
                ).props("outline color=negative")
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
                ui.notify(tr("schema.export_cancelled_8016ab"), type="warning")
                return
            except Exception as exc:
                ui.notify(
                    tr("schema.export_failed_exc_dd928b", exc=exc), type="negative"
                )
                return
            finally:
                progress.close()
                progress.delete()
            if count is None:  # application shutting down
                return
            ui.download(target, f"{table}.csv")
            ui.notify(
                tr("schema.count_rows_exported_b15359", count=count), type="positive"
            )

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
                        label=tr("schema.column_delimiter_99ca74"),
                    ),
                    "decimal": ui.select(
                        csv_format.DECIMALS,
                        value=start.decimal,
                        label=tr("schema.decimal_separator_f2ea84"),
                    ),
                    "date": ui.select(
                        csv_format.DATES,
                        value=start.date,
                        label=tr("schema.dates_842b7b"),
                    ),
                    "time": ui.select(
                        csv_format.TIMES,
                        value=start.time,
                        label=tr("schema.times_4b0f91"),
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
                    tr("schema.57014ff3d31a", table=table)
                    + (tr("schema.29c26c67953e") if for_spreadsheet else "")
                ).classes("text-lg font-semibold")
                ui.label(tr("schema.the_file_is_written_in_dbvisual_s_0c2f38")).classes(
                    "text-sm text-gray-600"
                )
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
                    ui.button(
                        tr("common.cancel"), on_click=lambda: dialog.submit(None)
                    ).props("flat")
                    ui.button(
                        tr("schema.export_f3e4fa"), icon="download", on_click=accept
                    ).props("color=primary")
            answer = await dialog
            dialog.delete()
            return answer

        def _import_csv_dialog(on_done) -> None:
            engine, dialect = ctx["engine"], ctx["dialect"]
            no_key = "No key (browse only)"
            with ui.dialog() as dlg, ui.card().classes("w-[860px] max-w-full gap-2"):
                ui.label(tr("schema.import_csv_eeec98")).classes(
                    "text-lg font-semibold"
                )
                ui.label(tr("schema.creates_a_new_table_from_a_utf_ad2ae2")).classes(
                    "text-sm text-gray-600"
                )
                tname = ui.input(tr("schema.new_table_name_088ad7")).classes("w-full")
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
                        tr("schema.ed3c4944ef3d", plan_row_count=plan.row_count)
                        + (
                            tr("schema.47ba72e590f4")
                            if candidates
                            else tr("schema.8269c219f2a6")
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
                                    "written": join_text(
                                        " | ",
                                        (
                                            raw or "(empty)"
                                            for raw, _value in line["values"]
                                        ),
                                    ),
                                    "read": join_text(
                                        " | ",
                                        (
                                            "(empty)"
                                            if value is None
                                            else csv_format.app_text(value)
                                            for _raw, value in line["values"]
                                        ),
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
                        ui.notify(
                            tr("schema.use_a_utf_8_encoded_csv_file_bc4a53"),
                            type="warning",
                        )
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
                ui.label(tr("schema.how_the_file_is_written_be8d63")).classes(
                    "text-sm font-semibold"
                )
                chosen = _format_controls(csv_format.DEFAULT, lambda: analyse())
                as_text = (
                    ui.select({}, label=tr("schema.keep_as_text_64e100"), multiple=True)
                    .props("dense outlined use-chips options-dense")
                    .classes("w-full")
                    .tooltip(
                        tr("schema.columns_to_store_exactly_as_written_such_2e2202")
                    )
                )
                as_text.on_value_change(lambda _e: analyse())
                problem = (
                    ui.label("").props('role="alert"').classes("text-sm text-red-700")
                )
                preview = ui.column().classes("w-full")
                key_select = ui.select(
                    [no_key], value=no_key, label=tr("schema.primary_key_f4bbf8")
                ).classes("w-full")
                key_note = ui.label(
                    tr("schema.a_primary_key_lets_sheets_and_forms_100918")
                ).classes("text-sm text-gray-600")

                def go() -> None:
                    if not tname.value or "text" not in holder:
                        ui.notify(
                            tr("schema.table_name_and_csv_are_required_1898ba"),
                            type="warning",
                        )
                        return
                    table_name, csv_text = tname.value, holder["text"]
                    key = None if key_select.value == no_key else key_select.value
                    try:
                        plan = plans.get(request_key())
                    except ValueError:
                        plan = None
                    if plan is None:
                        ui.notify(
                            tr("schema.the_file_cannot_be_read_with_these_3eacd8"),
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
                        done_message=tr("schema.b880555f7d2c", table_name=table_name),
                    )

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
                    review = ui.button(
                        tr("schema.review_ddl_d27125"), on_click=go
                    ).props("color=primary")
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
            diagram = join_text("\n", lines)
            with ui.dialog() as dlg, ui.card().classes("w-[640px] gap-2"):
                ui.label(tr("schema.relationship_diagram_686662")).classes(
                    "text-lg font-semibold"
                )
                if edges:
                    ui.mermaid(diagram)
                else:
                    ui.label(
                        tr("schema.no_foreign_keys_are_declared_between_these_37e88c")
                    )
                ui.button(tr("analysis_view.close_bbfa77"), on_click=dlg.close).props(
                    "flat"
                )
            dlg.open()

        async def open_demo():
            from dbvisual.app.components.demo_chooser import open_sample_database

            def select_demo(connection_id):
                conns[:] = state.store.list_connections()
                conn_select.set_options(database_options(), value=connection_id)

            conn_select.disable()
            try:
                await open_sample_database(ui.navigate.to, select_demo)
            finally:
                if conn_select.value == demo_option:
                    conn_select.value = opened["id"]
                conn_select.enable()

        def select_database(event):
            if event.value == demo_option:
                return open_demo()
            load()

        conn_select.on_value_change(select_database)
        if demo:
            ui.timer(0, open_demo, once=True)
        load()  # also with nothing open: the page then says so
