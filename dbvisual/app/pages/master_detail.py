"""Master-detail page: a master form with linked editable detail grids.

Reuses the Form field widgets (master), the Sheet grid component (details) and
the core transactional save. Master + all detail edits commit atomically.

Master records are loaded a page at a time (ordered by primary key) while the
user steps through them, so opening the editor costs the same on a table of a
hundred rows or of a million.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from typing import Any

from nicegui import ui

from dbvisual.app.components.common import (
    application_inputs,
    confirm_discard,
    definition_list,
    icon_button,
    save_new_definition,
)
from dbvisual.app.components.form_field import FormField
from dbvisual.app.components.editor_busy import editor_io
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
from dbvisual.app.editor_query import count_rows, fetch_page
from dbvisual.app.sheet_service import (
    build_view,
    column_types,
    get_table,
    resolve_saved_engine,
)
from dbvisual.app.shell import editor_title, frame, guard_unsaved
from dbvisual.app.state import get_state
from dbvisual.core.introspect import get_columns, list_tables
from dbvisual.core.queryspec import Column, Filter, Param


# Master records kept in memory at once; stepping past either end loads the
# neighbouring page.
_MASTER_PAGE = 200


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
            tr(
                "master_detail.detail_table_needs_exactly_one_foreign_key_fe77b7",
                detail_table=detail_table,
                master_table=master_table,
            )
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
    conns = state.store.list_connections()

    with ui.dialog() as dialog, ui.card().classes("w-[680px] max-w-full gap-3"):
        ui.label(tr("master_detail.new_master_detail_367190")).classes(
            "text-lg font-semibold"
        )
        name = ui.input(tr("analysis_view.name_709a23")).classes("w-full")
        app_select, new_app = application_inputs()
        from dbvisual.core.resources import captions
        from dbvisual.app.workspace import active_id
        conn_select = ui.select(
            captions(conns),
            label=tr("query_picker.connection_6512ee"),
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
                result.set_text(
                    tr("master_detail.the_schema_could_not_be_read_exc_a66934", exc=exc)
                )
                return
            result.set_text("")
            with box:
                master_sel = ui.select(
                    tables, label=tr("master_detail.master_table_848843")
                ).classes("w-full")
                detail_sel = ui.select(
                    tables,
                    label=tr("master_detail.detail_tables_c7a2f6"),
                    multiple=True,
                ).classes("w-full")
            ctx.update(metadata=metadata, master=master_sel, details=detail_sel)

        conn_select.on_value_change(lambda _e: load_schema())
        if active_id() in conn_select.options:
            conn_select.value = active_id()

        def save() -> None:
            metadata, master = ctx.get("metadata"), ctx.get("master")
            if metadata is None or master is None or not master.value:
                result.set_text(
                    tr("master_detail.choose_a_connection_and_the_master_table_4d910a")
                )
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
                app_select, new_app, "master_detail", name.value, md
            )
            if problem:
                result.set_text(problem)
                return
            dialog.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("common.save"), on_click=save).props("color=primary")
    dialog.open()


@ui.page("/master-detail")
def master_detail_page() -> None:
    """List saved master-detail definitions."""
    with frame(active="/master-detail"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(tr("master_detail.master_detail_eac287")).classes(
                "text-2xl font-bold"
            )
            ui.button(
                tr("forms.new_6403f2"),
                icon="add",
                on_click=lambda: _create_dialog(refresh),
            ).props("color=primary")
        refresh = definition_list(
            "master_detail", tr("master_detail.no_saved_master_detail_f7e444")
        )


@ui.page("/master-detail/{definition_id}")
async def master_detail_editor(definition_id: int) -> None:
    """Open a master-detail: master form + linked detail grids, atomic save."""
    state = get_state()

    with frame(active="/master-detail"):
        definition = state.store.get_definition(definition_id)
        if definition is None or definition["kind"] != "master_detail":
            ui.label(tr("master_detail.master_detail_not_found_f0d525")).classes(
                "text-red-600"
            )
            return
        md = MasterDetailSpec.from_json(definition["queryspec_json"])
        conn = state.store.get_connection(md.connection_id)
        if conn is None:
            ui.label(tr("forms.connection_not_available_4af052")).classes(
                "text-red-600"
            )
            return

        try:
            engine, metadata = resolve_saved_engine(conn, state.secrets)
            master_view = build_view(md.master_spec, metadata)
            master_table = get_table(metadata, md.master_spec.main_table)
            window = await editor_io(
                fetch_page, engine, metadata, md.master_spec, {}, 0, _MASTER_PAGE
            )
            if window is None:
                return
            masters = window.rows
            total_masters = await editor_io(
                count_rows, engine, metadata, md.master_spec, {}
            )
            if total_masters is None:
                return
        except Exception as exc:
            ui.label(tr("master_detail.unable_to_open_exc_9029b1", exc=exc)).classes(
                "text-red-600"
            )
            return

        master_types = column_types(metadata, master_view)
        # ``page`` is the window of masters held in memory; ``index`` the
        # position of the displayed record inside it.
        st: dict[str, Any] = {
            "index": 0,
            "is_new": not masters,
            "page": 0,
            "has_next": window.has_next,
            "total": total_masters,
        }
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
            return not has_changes() or await confirm_discard()

        guard_unsaved(has_changes)

        editor_title(
            definition["name"],
            "/master-detail",
            tr("master_detail.master_detail_eac287"),
        )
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

        async def render() -> None:
            master_box.clear()
            details_box.clear()
            master_fields.clear()
            detail_grids.clear()
            record = current_master()
            st["original"] = None if st["is_new"] else dict(record)
            total = st["total"]
            shown = 0 if st["is_new"] else st["page"] * _MASTER_PAGE + st["index"] + 1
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

            # Keep edits made while related records are still loading.
            st["displayed"] = gather_master()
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
                        loaded = await editor_io(
                            load_details, engine, metadata, dq, pk_val
                        )
                        if loaded is None:
                            return
                        _df, rows = loaded
                    grid = SheetGrid(dview, rows)
                    detail_grids.append((dq, dview, dtable, grid))
            pos.set_text(
                tr("master_detail.e39931f5a50f", shown=shown, total=total)
                + (tr("forms.ebe1ab13f315") if st["is_new"] else "")
            )

        async def load_window(page: int) -> bool:
            """Replace the masters in memory with page ``page``; False on error."""
            nonlocal masters
            try:
                fetched = await editor_io(
                    fetch_page, engine, metadata, md.master_spec, {}, page, _MASTER_PAGE
                )
                total = await editor_io(
                    count_rows, engine, metadata, md.master_spec, {}
                )
                if fetched is None or total is None:
                    return False
                st["total"] = total
            except Exception as exc:
                ui.notify(
                    tr(
                        "master_detail.the_records_could_not_be_loaded_exc_602912",
                        exc=exc,
                    ),
                    type="negative",
                )
                return False
            masters = fetched.rows
            st.update(page=page, has_next=fetched.has_next)
            return True

        async def go(delta: int) -> None:
            if not masters:
                return
            target, page = st["index"] + delta, st["page"]
            if st["is_new"]:
                target = st["index"]  # leaving the blank record shows the last one
            elif target < 0 and page == 0:
                return
            elif target >= len(masters) and not st["has_next"]:
                return
            if not await may_replace_record():
                return
            if target < 0:
                if not await load_window(page - 1):
                    return
                target = len(masters) - 1
            elif target >= len(masters):
                if not await load_window(page + 1):
                    return
                target = 0
            st["is_new"] = False
            st["index"] = max(0, min(len(masters) - 1, target))
            await render()

        async def new_master() -> None:
            if not await may_replace_record():
                return
            st["is_new"] = True
            await render()

        async def reload() -> None:
            """Show the current position again from the database after a save."""
            page = st["page"]
            if st["is_new"]:
                # A new master sorts by its key: show the last page, where a
                # generated key normally lands.
                page = max(0, (st["total"]) // _MASTER_PAGE)
            if not await load_window(page):
                return
            if not masters and page > 0:  # the page emptied (rows were deleted)
                if not await load_window(page - 1):
                    return
            was_new = st["is_new"]
            st["is_new"] = not masters
            st["index"] = (
                max(0, len(masters) - 1)
                if was_new
                else min(st["index"], max(0, len(masters) - 1))
            )
            await render()

        async def save() -> None:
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
                ui.notify(
                    tr("master_detail.fix_the_validation_errors_f7e7e6"),
                    type="negative",
                )
                return
            record = current_master()
            try:
                plan = _plan(master_record, details, record)
            except ValueError as exc:
                ui.notify(
                    tr("master_detail.the_changes_cannot_be_saved_exc_14d67c", exc=exc),
                    type="negative",
                )
                return
            try:
                await editor_io(execute_save, engine, plan)
            except ConflictError:
                discard.set_visibility(True)
                ui.notify(
                    tr("master_detail.a_record_changed_in_the_database_your_8e659f"),
                    type="warning",
                )
                return
            except Exception as exc:
                ui.notify(
                    tr("master_detail.save_cancelled_rollback_exc_137370", exc=exc),
                    type="negative",
                )
                return
            await reload()
            discard.set_visibility(False)
            ui.notify(
                tr("master_detail.master_and_detail_saved_f9438a"), type="positive"
            )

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
            icon_button(
                "chevron_left",
                tr("master_detail.previous_master_record_a7bb80"),
                lambda: go(-1),
            ).mark("previous-master")
            icon_button(
                "chevron_right",
                tr("master_detail.next_master_record_d82f78"),
                lambda: go(1),
            ).mark("next-master")
            ui.button(
                tr("master_detail.new_master_2f053b"), icon="add", on_click=new_master
            ).props("outline")
            discard = ui.button(
                tr("master_detail.discard_edits_and_reload_f2f7c0"),
                on_click=ui.navigate.reload,
            ).props("outline")
            discard.set_visibility(False)
            ui.button(
                tr("master_detail.save_all_9b0ce2"), icon="save", on_click=save
            ).props("color=primary")

        await render()
