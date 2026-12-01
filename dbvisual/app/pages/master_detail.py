"""Master-detail page: a master form with linked editable detail grids.

Reuses the Form field widgets (master), the Sheet grid component (details) and
the core transactional save. Master + all detail edits commit atomically.

The page loads every master record of the query to offer previous/next
navigation, so it suits master tables of a size that is comfortable to step
through; use a sheet with filters to work on a large table.
"""

from __future__ import annotations

from typing import Any

from nicegui import ui

from dbvisual.app.components.common import (
    DEFAULT_APPLICATION,
    confirm,
    definition_list,
    icon_button,
    save_new_definition,
)
from dbvisual.app.components.form_field import FormField
from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.form_service import FieldConfig
from dbvisual.app.master_detail_service import (
    ConflictError,
    DetailChange,
    DetailQuery,
    MasterDetailSpec,
    build_save_plan,
    execute_save,
    load_details,
    suggest_detail_fk,
)
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import (
    build_view,
    get_table,
    load_rows,
    resolve_saved_engine,
)
from dbvisual.app.shell import frame, guard_unsaved, leave
from dbvisual.app.state import get_state
from dbvisual.core.introspect import get_columns, list_tables
from dbvisual.core.queryspec import Column, Filter, Param


def _param_type(metadata: Any, table: str, column: str) -> str:
    """Logical parameter type matching a key column's SQL type."""
    sql_type = next(
        (c.type for c in get_columns(metadata, table) if c.name == column), ""
    ).lower()
    return "integer" if "int" in sql_type else "string"


def build_detail_query(
    metadata: Any,
    master_table: str,
    detail_table: str,
    cols: list[str],
    related: list[str],
) -> DetailQuery:
    """Build a detail query-spec with a single FK parameter to the master."""
    suggestion = suggest_detail_fk(metadata, master_table, detail_table)
    if suggestion is None:
        raise ValueError(
            f"{detail_table} needs exactly one foreign key to the single-column "
            f"primary key of {master_table}."
        )
    fk_column, _remote = suggestion
    spec = build_queryspec(metadata, detail_table, cols, related)
    param_name = f"master_{fk_column}"
    spec.filters.append(
        Filter(
            column=Column(table=detail_table, name=fk_column),
            op="eq",
            param=param_name,
        )
    )
    spec.params.append(
        Param(name=param_name, type=_param_type(metadata, detail_table, fk_column))
    )
    return DetailQuery(
        title=detail_table, spec=spec, param_name=param_name, fk_column=fk_column
    )


def _create_dialog(on_saved) -> None:
    """Create a master-detail: master query + one or more detail queries."""
    state = get_state()
    apps = state.store.list_applications()
    conns = state.store.list_connections()

    with ui.dialog() as dialog, ui.card().classes("w-[680px] max-w-full gap-3"):
        ui.label("New master-detail").classes("text-lg font-semibold")
        name = ui.input("Name").classes("w-full")
        app_select = ui.select(
            {a["id"]: a["name"] for a in apps},
            label="Application",
            value=apps[0]["id"] if apps else None,
        ).classes("w-full")
        if not apps:
            ui.label(
                f"It will be stored in a new application named “{DEFAULT_APPLICATION}”."
            ).classes("text-sm text-gray-600")
        conn_select = ui.select(
            {c["id"]: c["name"] for c in conns}, label="Connection"
        ).classes("w-full")
        box = ui.column().classes("w-full gap-3")
        result = ui.label("").props('role="status"').classes("text-sm text-red-700")
        ctx: dict[str, Any] = {}

        def load_schema() -> None:
            box.clear()
            ctx.clear()
            cid = conn_select.value
            conn = state.store.get_connection(int(cid)) if cid is not None else None
            if conn is None:
                return
            try:
                _e, metadata = resolve_saved_engine(conn, state.secrets, refresh=True)
                tables = list_tables(metadata)
            except Exception as exc:
                result.set_text(f"The schema could not be read: {exc}")
                return
            result.set_text("")
            with box:
                master_sel = ui.select(tables, label="Master table").classes("w-full")
                detail_sel = ui.select(
                    tables, label="Detail tables", multiple=True
                ).classes("w-full")
            ctx.update(metadata=metadata, master=master_sel, details=detail_sel)

        conn_select.on_value_change(lambda _e: load_schema())

        def save() -> None:
            metadata, master = ctx.get("metadata"), ctx.get("master")
            if metadata is None or master is None or not master.value:
                result.set_text("Choose a connection and the master table.")
                return
            try:
                master_cols = [c.name for c in get_columns(metadata, master.value)]
                master_spec = build_queryspec(metadata, master.value, master_cols, [])
                details = [
                    build_detail_query(
                        metadata,
                        master.value,
                        table,
                        [c.name for c in get_columns(metadata, table)],
                        [],
                    )
                    for table in ctx["details"].value or []
                ]
            except ValueError as exc:
                result.set_text(str(exc))
                return
            md = MasterDetailSpec(
                connection_id=int(conn_select.value),
                master_spec=master_spec,
                details=details,
            )
            problem = save_new_definition(
                app_select, None, "master_detail", name.value, md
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


@ui.page("/master-detail")
def master_detail_page() -> None:
    """List saved master-detail definitions."""
    with frame(active="/master-detail"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Master-Detail").classes("text-2xl font-bold")
            ui.button(
                "New", icon="add", on_click=lambda: _create_dialog(refresh)
            ).props("color=primary")
        refresh = definition_list("master_detail", "No saved master-detail.")


@ui.page("/master-detail/{definition_id}")
def master_detail_editor(definition_id: int) -> None:
    """Open a master-detail: master form + linked detail grids, atomic save."""
    state = get_state()

    with frame(active="/master-detail"):
        definition = state.store.get_definition(definition_id)
        if definition is None or definition["kind"] != "master_detail":
            ui.label("Master-detail not found.").classes("text-red-600")
            return
        md = MasterDetailSpec.from_json(definition["queryspec_json"])
        conn = state.store.get_connection(md.connection_id)
        if conn is None:
            ui.label("Connection not available.").classes("text-red-600")
            return

        try:
            engine, metadata = resolve_saved_engine(conn, state.secrets)
            master_view = build_view(md.master_spec, metadata)
            master_table = get_table(metadata, md.master_spec.main_table)
            _f, masters = load_rows(engine, metadata, md.master_spec)
        except Exception as exc:
            ui.label(f"Unable to open: {exc}").classes("text-red-600")
            return

        master_types = {
            c.field: t
            for c in master_view.columns
            for t in [
                {gc.name: gc.type for gc in get_columns(metadata, c.table)}.get(
                    c.column, ""
                )
            ]
        }
        st: dict[str, Any] = {"index": 0, "is_new": not masters}
        master_fields: dict[str, FormField] = {}
        detail_grids: list[tuple[DetailQuery, Any, Any, SheetGrid]] = []

        def gather_master() -> dict[str, Any]:
            return {f: fw.value for f, fw in master_fields.items()}

        def has_changes() -> bool:
            """True when the master fields or any detail grid hold unsaved edits."""
            if master_fields and gather_master() != st.get("displayed"):
                return True
            return any(any(grid.collect_changes()) for *_, grid in detail_grids)

        async def may_replace_record() -> bool:
            """Ask before a navigation that would discard the current edits."""
            if not has_changes():
                return True
            return await confirm(
                "Discard unsaved changes?",
                "The master record or its details have changes that were not "
                "saved. Moving to another record discards them.",
                "Discard changes",
            )

        guard_unsaved(has_changes)

        ui.label(definition["name"]).classes("text-2xl font-bold")
        pos = ui.label("").classes("text-sm text-gray-500")
        master_box = ui.column().classes("w-full max-w-2xl gap-2")
        details_box = ui.column().classes("w-full gap-4")

        def current_master() -> dict[str, Any]:
            if st["is_new"] or not masters:
                return {}
            return masters[st["index"]]

        def master_pk_value(record: dict[str, Any]) -> Any:
            # Details link to a single-column master key (see suggest_detail_fk).
            if not master_view.pk_fields:
                return None
            return record.get(master_view.pk_fields[0])

        def render() -> None:
            master_box.clear()
            details_box.clear()
            master_fields.clear()
            detail_grids.clear()
            record = current_master()
            st["original"] = None if st["is_new"] else dict(record)
            total = len(masters)
            shown = 0 if st["is_new"] else st["index"] + 1
            pos.set_text(
                f"Master {shown} of {total}" + (" (new)" if st["is_new"] else "")
            )
            with master_box:
                for c in master_view.columns:
                    fc = FieldConfig(field=c.field, label=c.header)
                    fw = FormField(
                        fc,
                        editable=c.field in master_view.writable_fields(st["is_new"]),
                        col_type=master_types.get(c.field, ""),
                    )
                    fw.value = record.get(c.field)
                    master_fields[c.field] = fw

            pk_val = master_pk_value(record)
            with details_box:
                for dq in md.details:
                    ui.label(dq.title or dq.spec.main_table).classes(
                        "text-lg font-semibold"
                    )
                    dview = build_view(dq.spec, metadata)
                    dtable = get_table(metadata, dq.spec.main_table)
                    rows: list[dict[str, Any]] = []
                    if pk_val is not None:
                        _df, rows = load_details(engine, metadata, dq, pk_val)
                    grid = SheetGrid(dview, rows)
                    detail_grids.append((dq, dview, dtable, grid))
            # Reference for has_changes(): the widgets' values right after display.
            st["displayed"] = gather_master()

        async def go(delta: int) -> None:
            if not masters:
                return
            target = max(0, min(len(masters) - 1, st["index"] + delta))
            if target == st["index"] and not st["is_new"]:
                return
            if not await may_replace_record():
                return
            st["is_new"] = False
            st["index"] = target
            render()

        async def new_master() -> None:
            if not await may_replace_record():
                return
            st["is_new"] = True
            render()

        def reload() -> None:
            nonlocal masters
            _f2, masters = load_rows(engine, metadata, md.master_spec)
            st["is_new"] = not masters
            st["index"] = min(st["index"], max(0, len(masters) - 1))
            render()

        def save() -> None:
            master_record = gather_master()
            errs = [m for fw in master_fields.values() for m in fw.validate()]
            details: list[DetailChange] = []
            for dq, dview, dtable, grid in detail_grids:
                if grid.has_errors():
                    errs.append(f"Detail {dq.title or dq.spec.main_table}")
                ins, upd, dele, orig = grid.collect_changes_with_originals()
                details.append(
                    DetailChange(
                        view=dview,
                        table=dtable,
                        fk_column=dq.fk_column,
                        inserts=ins,
                        updates=upd,
                        deletes=dele,
                        update_originals=orig,
                    )
                )
            if errs:
                ui.notify("Fix the validation errors.", type="negative")
                return
            record = current_master()
            try:
                plan = _plan(master_record, details, record)
            except ValueError as exc:
                ui.notify(f"The changes cannot be saved: {exc}", type="negative")
                return
            try:
                execute_save(engine, plan)
            except ConflictError:
                discard.set_visibility(True)
                ui.notify(
                    "A record changed in the database. Your edits are still visible.",
                    type="warning",
                )
                return
            except Exception as exc:
                ui.notify(f"Save cancelled (rollback): {exc}", type="negative")
                return
            reload()
            discard.set_visibility(False)
            ui.notify("Master and detail saved.", type="positive")

        def _plan(master_record, details, record):
            return build_save_plan(
                master_view=master_view,
                master_table=master_table,
                master_record=master_record,
                master_is_new=st["is_new"],
                master_original=st.get("original"),
                details=details,
                master_pk_value=None if st["is_new"] else master_pk_value(record),
            )

        with ui.row().classes("items-center gap-2"):
            icon_button("chevron_left", "Previous master record", lambda: go(-1)).mark(
                "previous-master"
            )
            icon_button("chevron_right", "Next master record", lambda: go(1)).mark(
                "next-master"
            )
            ui.button("New master", icon="add", on_click=new_master).props("outline")
            discard = ui.button(
                "Discard edits and reload", on_click=ui.navigate.reload
            ).props("outline")
            discard.set_visibility(False)
            ui.button("Save all", icon="save", on_click=save).props("color=primary")
            ui.button(
                "Back", icon="arrow_back", on_click=lambda: leave("/master-detail")
            ).props("flat")

        render()
