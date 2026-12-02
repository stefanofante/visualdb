"""Sheets page: list, create and open editable Excel-like sheets.

A sheet is a ``kind='sheet'`` definition holding a :class:`SheetSpec`
(query-spec + connection id). Opening a sheet compiles the query with the core,
executes it and renders an editable :class:`SheetGrid`; saving applies all edits
in a single transaction via the core CRUD helpers.
"""

from __future__ import annotations

from typing import Any

from nicegui import background_tasks, ui

from dbvisual.app.analysis.dataset import row_key
from dbvisual.app.analysis.sources import SheetSource
from dbvisual.app.components.analysis_host import AnalysisHost
from dbvisual.app.components.change_review import review_changes
from dbvisual.app.components.common import (
    application_inputs,
    definition_list,
    save_new_definition,
)
from dbvisual.app.components.definition_json import edit_definition_json
from dbvisual.app.components.editor_query import EditorPager
from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.components.query_picker import QueryPicker
from dbvisual.app.components.views_ui import open_views_dialog
from dbvisual.app.components.webhooks_ui import open_webhooks_dialog
from dbvisual.app.editor_changes import save_reviewed
from dbvisual.app.rls import (
    RLS_ROLE_NOTE,
    identity_changed,
    open_identity,
    rls_available,
)
from dbvisual.app.sheet_service import (
    SheetSpec,
    build_operations,
    build_view,
    get_table,
    resolve_saved_engine,
)
from dbvisual.app.shell import editor_title, frame, guard_unsaved
from dbvisual.app.state import get_state
from dbvisual.meta.attachments import AttachmentStore


def _create_dialog(on_saved) -> None:
    """Open the query-builder dialog to create a new sheet."""
    with ui.dialog() as dialog, ui.card().classes("w-[620px] max-w-full gap-3"):
        ui.label("New sheet").classes("text-lg font-semibold")
        name = ui.input("Sheet name").classes("w-full")
        app_select, new_app = application_inputs()

        rls_box = ui.checkbox("Row-level security (PostgreSQL only)").classes("w-full")
        rls_note = ui.label(RLS_ROLE_NOTE).classes("text-xs text-amber-700")

        def on_connection(conn: dict[str, Any] | None) -> None:
            available = bool(conn and rls_available(conn))
            rls_box.set_visibility(available)
            rls_note.set_visibility(available)
            if not available:
                rls_box.value = False

        result = ui.label("").props('role="status"').classes("text-sm text-red-700")
        picker = QueryPicker(result.set_text, on_connection=on_connection)
        result.move()  # keep the message below the picker's inputs
        on_connection(None)

        def save() -> None:
            try:
                spec = picker.spec()
            except ValueError as exc:
                result.set_text(str(exc))
                return
            sheet_spec = SheetSpec(
                connection_id=picker.connection_id, spec=spec, rls=bool(rls_box.value)
            )
            problem = save_new_definition(
                app_select, new_app, "sheet", name.value, sheet_spec
            )
            if problem:
                result.set_text(problem)
                return
            dialog.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Save", on_click=save).props("color=primary")

    dialog.open()


@ui.page("/sheets")
def sheets_page() -> None:
    """List saved sheets with create / open / rename / delete actions."""
    with frame(active="/sheets"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Sheets").classes("text-2xl font-bold")
            ui.button(
                "New sheet", icon="add", on_click=lambda: _create_dialog(refresh)
            ).props("color=primary")
        refresh = definition_list("sheet", "No saved sheets.")


@ui.page("/sheets/{definition_id}")
async def sheet_editor(
    definition_id: int, analysis: str = "", connection_id: int = 0, table: str = ""
) -> None:
    """Open a saved sheet as an editable grid with transactional save."""
    state = get_state()

    with frame(active="/sheets"):
        definition = state.store.get_definition(definition_id)
        temporary = definition_id == 0 and bool(connection_id and table)
        if temporary:
            from dbvisual.app.query_builder import build_queryspec

            connection = state.store.get_connection(connection_id)
            try:
                _, md = resolve_saved_engine(connection, state.secrets)
                query = build_queryspec(md, table, list(md.tables[table].c.keys()), [])
                model = SheetSpec(connection_id=connection_id, spec=query)
                definition = {
                    "id": 0,
                    "name": f"{connection['name']} · {table}",
                    "kind": "sheet",
                    "app_id": 0,
                    "temporary": True,
                    "queryspec_json": model.to_json(),
                }
            except Exception as exc:
                ui.label(f"Unable to view table: {exc}").classes("text-negative")
                return
        if definition is None or definition["kind"] != "sheet":
            ui.label("Sheet not found.").classes("text-red-600")
            return

        sheet_spec = SheetSpec.from_json(definition["queryspec_json"])
        conn = state.store.get_connection(sheet_spec.connection_id)
        if conn is None:
            ui.label("The sheet's connection is not available.").classes("text-red-600")
            return

        try:
            identity, session_settings = open_identity(conn, sheet_spec.rls)
            engine, metadata = resolve_saved_engine(
                conn, state.secrets, session_settings=session_settings
            )
            engine = engine.execution_options(dbvisual_definition_id=definition_id)
            view = build_view(sheet_spec.spec, metadata)
        except Exception as exc:
            ui.label(f"Unable to open the sheet: {exc}").classes("text-red-600")
            ui.link("Identity / Row-Level Security", "/settings#identity")
            return

        def has_changes() -> bool:
            return any(grid.collect_changes())

        def stale_identity() -> bool:
            """Refuse to read or write under an identity that was since changed."""
            if not identity_changed(conn, sheet_spec.rls, identity):
                return False
            ui.notify(
                "The local identity changed. Reopen this sheet to continue.",
                type="warning",
            )
            return True

        with ui.row().classes("w-full items-center justify-between"):
            editor_title(
                definition["name"],
                f"/schema?connection_id={connection_id}" if temporary else "/sheets",
                "Database" if temporary else "Sheets",
            )
            if temporary and not view.pk_fields:
                ui.label("Read-only: this table has no primary key.").classes("text-sm")
            with ui.row().classes("gap-2"):
                save_btn = ui.button("Save", icon="save").props("color=primary")
                host = AnalysisHost(definition, None)
                host.button()
                with ui.dropdown_button("More", icon="more_horiz").props(
                    "flat"
                ) as more:
                    with ui.column().classes("gap-0"):
                        ui.button(
                            "Views",
                            icon="bookmark",
                            on_click=lambda: open_views_dialog(
                                definition["id"],
                                grid.capture_view,
                                grid.apply_view,
                            ),
                        ).props("flat").set_visibility(not temporary)
                        ui.button(
                            "Webhook",
                            icon="webhook",
                            on_click=lambda: open_webhooks_dialog(
                                definition["id"], sheet_spec.spec.main_table
                            ),
                        ).props("flat").set_visibility(not temporary)

                        async def open_definition() -> None:
                            if await pager.allow_navigation():
                                edit_definition_json(definition, ui.navigate.reload)

                        ui.button(
                            "Definition", icon="data_object", on_click=open_definition
                        ).props("flat").tooltip(
                            "Validation rules, formulas, totals and attachment columns"
                        ).set_visibility(not temporary)

                more.set_visibility(not temporary)

        # ``?analysis=<id>`` opens that saved analysis once the data is shown.
        wanted = {"analysis": analysis}

        def show_page(rows):
            grid.reload(rows)
            grid_box.set_visibility(True)
            save_btn.set_enabled(bool(view.pk_fields))
            # A new page, new filters or a reload after save: the analysis
            # rereads the whole filtered query.
            host.changed(reload=True)
            if wanted["analysis"]:
                background_tasks.create(host.open_saved(wanted.pop("analysis")))
                wanted["analysis"] = ""

        pager = EditorPager(
            engine,
            metadata,
            definition,
            sheet_spec,
            has_changes,
            show_page,
            blocked=stale_identity,
        )
        with host.layout():
            grid_box = ui.column().classes("w-full")
        with grid_box:
            grid = SheetGrid(
                view,
                [],
                rules=sheet_spec.rules,
                formulas=sheet_spec.formulas,
                totals=sheet_spec.totals,
                attachment_fields=sheet_spec.attachment_fields,
                attachments=AttachmentStore(),
                app_id=definition["app_id"],
            )
        guard_unsaved(has_changes)
        host.source = SheetSource(
            definition, engine, metadata, sheet_spec.spec, view, grid, pager
        )
        # Every edit, filter, sort and selection in the grid reaches the analysis.
        grid.on_change(host.changed)
        host.apply_view = lambda saved: grid.apply_analysis_view(
            saved.search,
            saved.column_filters,
            saved.sort,
            set(saved.selected_keys),
            lambda row: row_key(row, view.pk_fields),
        )

        grid_box.set_visibility(False)
        save_btn.disable()
        await pager.refresh()
        if not view.pk_fields:
            grid.grid.run_grid_method("setGridOption", "readOnlyEdit", True)
            save_btn.disable()

        async def save() -> None:
            if stale_identity():
                return
            if grid.has_errors():
                ui.notify(
                    "Fix the validation errors before saving.",
                    type="negative",
                )
                return
            inserts, updates, deletes, originals = grid.collect_changes_with_originals()
            table = get_table(metadata, sheet_spec.spec.main_table)
            try:
                ops = build_operations(
                    view,
                    table,
                    inserts=inserts,
                    updates=updates,
                    deletes=deletes,
                    update_originals=originals,
                )
            except ValueError as exc:
                ui.notify(f"A date or time cell is not valid: {exc}", type="negative")
                return
            if not ops:
                ui.notify("No changes to save.", type="info")
                return
            try:
                outcome = await review_changes(
                    engine,
                    ops,
                    lambda reviewed: save_reviewed(
                        engine,
                        reviewed,
                        view,
                        grid.attachment_draft,
                        sheet_spec.attachment_fields,
                    ),
                )
            except Exception as exc:
                ui.notify(f"Save failed: {exc}", type="negative")
                return
            if outcome == "cancelled":
                return
            # Reload in both remaining cases: the page then shows what the
            # database holds, including versions the user chose to keep.
            await pager.refresh()
            if outcome == "saved":
                ui.notify("Changes saved.", type="positive")

        save_btn.on_click(save)
