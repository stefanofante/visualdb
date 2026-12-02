"""Reports page: read-only data views with params, filters, grouping and charts.

A report is a ``kind='report'`` definition (:class:`ReportSpec`). It never writes
to the target database. Data comes from the query builder or a read-only custom
SQL string; results render in a read-only ``ui.aggrid``. **Analyze** opens the
live analysis of the same rows: charts, statistics and calculated columns.

What an export contains
    CSV export and both snapshots write *the rows the grid is showing*: after
    the search box and, in the plain grid, after the column filters and sort the
    user set in the browser. The grouped view has no column filters; there the
    search box and the grouping settings define the content.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from nicegui import run, ui

from dbvisual.app.ai.ui import ai_generate_dialog, ai_settings_dialog
from dbvisual.app.analysis.dataset import row_key
from dbvisual.app.analysis.sources import ReportSource
from dbvisual.app.components.analysis_host import AnalysisHost
from dbvisual.app.components.common import (
    apply_grid_view,
    application_inputs,
    definition_list,
    save_new_definition,
)
from dbvisual.app.components.definition_json import edit_definition_json
from dbvisual.app.components.query_picker import QueryPicker
from dbvisual.app.components.views_ui import open_views_dialog
from dbvisual.app.editor_query import collect_params
from dbvisual.app.exports import spreadsheet_csv
from dbvisual.app.numeric import plain_number
from dbvisual.app.report_service import (
    DEFAULT_REPORT_ROWS,
    REPORT_ROW_CHOICES,
    ReportSpec,
    flatten_group_rows,
    group_row_keys,
    full_text_filter,
    group_with_subtotals,
    load_report,
)
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.shell import editor_title, frame
from dbvisual.app.snapshot_service import write_html_snapshot, write_xlsx_snapshot
from dbvisual.app.state import get_state
from dbvisual.core.rowstream import Cancelled, CancelToken


def _create_dialog(on_saved) -> None:
    """Create a report from the query builder or a read-only custom SQL string."""
    with ui.dialog() as dialog, ui.card().classes("w-[640px] max-w-full gap-3"):
        ui.label("New report").classes("text-lg font-semibold")
        name = ui.input("Report name").classes("w-full")
        app_select, new_app = application_inputs()
        source = ui.toggle(
            {"builder": "Query builder", "custom": "Custom SQL (read-only)"},
            value="builder",
        )
        result = ui.label("").props('role="status"').classes("text-sm text-red-700")
        picker = QueryPicker(result.set_text, related_label="Related tables")

        with ui.column().classes("w-full gap-2") as custom_box:
            custom_sql = ui.textarea(
                placeholder="SELECT ... (read-only, bind with :param)"
            ).classes("w-full")

            def _open_ai() -> None:
                if picker.connection_id is None:
                    ui.notify("Choose a connection first.", type="warning")
                    return
                ai_generate_dialog(picker.connection_id, custom_sql.set_value)

            with ui.row().classes("gap-2"):
                ui.button(
                    "Generate with AI", icon="auto_awesome", on_click=_open_ai
                ).props("outline size=sm")
                ui.button(
                    "AI settings", icon="settings", on_click=ai_settings_dialog
                ).props("flat size=sm")
        result.move()  # keep the message below every input

        def _toggle_source() -> None:
            picker.show_tables(source.value == "builder")
            custom_box.set_visibility(source.value == "custom")

        source.on_value_change(lambda _e: _toggle_source())
        _toggle_source()

        def save() -> None:
            if picker.connection_id is None:
                result.set_text("Choose a connection.")
                return
            if source.value == "custom":
                report = ReportSpec(
                    connection_id=picker.connection_id,
                    source="custom",
                    custom_sql=custom_sql.value or "",
                )
            else:
                try:
                    spec = picker.spec()
                except ValueError as exc:
                    result.set_text(str(exc))
                    return
                report = ReportSpec(
                    connection_id=picker.connection_id, source="builder", spec=spec
                )
            # The read-only check on custom SQL is part of the shared definition
            # checks, so it runs before anything is stored.
            problem = save_new_definition(
                app_select, new_app, "report", name.value, report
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


@ui.page("/reports")
def reports_page() -> None:
    """List saved reports with create / open / rename / delete actions."""
    with frame(active="/reports"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label("Reports").classes("text-2xl font-bold")
            ui.button(
                "New report", icon="add", on_click=lambda: _create_dialog(refresh)
            ).props("color=primary")
        refresh = definition_list("report", "No saved reports.")


@ui.page("/reports/{definition_id}")
def report_viewer(definition_id: int, analysis: str = "") -> None:
    """Open a report: prompt params, load data, show table + chart, export."""
    state = get_state()

    with frame(active="/reports"):
        definition = state.store.get_definition(definition_id)
        if definition is None or definition["kind"] != "report":
            ui.label("Report not found.").classes("text-red-600")
            return
        report = ReportSpec.from_json(definition["queryspec_json"])
        conn = state.store.get_connection(report.connection_id)
        if conn is None:
            ui.label("Connection not available.").classes("text-red-600")
            return

        try:
            engine, metadata = resolve_saved_engine(conn, state.secrets)
        except Exception as exc:
            ui.label(f"Unable to open the report: {exc}").classes("text-red-600")
            return

        editor_title(definition["name"], "/reports", "Reports")
        # ``row_key`` is the hidden column carrying each row's position in
        # ``rows``; it is how rows read back from the browser are matched to the
        # server copies (which keep exact decimals and real dates).
        state_holder: dict[str, Any] = {
            "fields": [],
            "rows": [],
            "grid": None,
            "grouped": False,
            "row_key": "__row__",
            "truncated": False,  # the load stopped at the row limit
            "loading": None,  # CancelToken of the load in progress
        }

        # --- parameter prompts (before loading data) -----------------------
        param_inputs: dict[str, Any] = {}
        if report.params:
            with ui.row().classes("w-full items-end gap-2 flex-wrap"):
                for p in sorted(report.params, key=lambda x: x.order):
                    label = (p.label or p.name) + (" *" if p.required else "")
                    default = p.default
                    if isinstance(default, list):
                        default = ", ".join(map(str, default))
                    param_inputs[p.name] = ui.input(
                        label, value=None if default is None else str(default)
                    ).classes("w-48")

        # ``debounce``: the grid and the analysis follow when typing pauses,
        # instead of redrawing a large result at every key.
        search = (
            ui.input(placeholder="Search in the report...")
            .props("dense clearable debounce=250")
            .classes("w-72")
        )
        with (
            ui.expansion("Grouping and subtotals", icon="table_rows").classes("w-full"),
            ui.row().classes("items-end gap-2 flex-wrap"),
        ):
            group_sel = ui.select([], label="Group by (levels)", multiple=True).classes(
                "w-64"
            )
            gval_sel = ui.select([], label="Subtotal field").classes("w-40")
            gagg_sel = ui.select(
                ["sum", "avg", "count", "min", "max"], value="sum", label="Aggregate"
            ).classes("w-32")
            gsort_sel = ui.select(
                {"caption": "Caption", "total": "Subtotal"},
                value="caption",
                label="Sort groups by",
            ).classes("w-40")
            gdesc = ui.switch("Descending")
            ui.button(
                "Apply grouping",
                icon="playlist_add_check",
                on_click=lambda: apply_grouping(),
            ).props("color=primary")
            ui.button("Clear", icon="clear", on_click=lambda: clear_grouping()).props(
                "flat"
            )

        status = ui.label("").props('role="status"').classes("text-sm text-gray-600")
        source = ReportSource(definition, engine, metadata, report)
        host = AnalysisHost(definition, source, on_data=lambda s: follow_reread(s))

        def locate(key):
            from dbvisual.app.analysis.dataset import row_key
            import json

            grid = state_holder.get("grid")
            index = next(
                (
                    i
                    for i, row in enumerate(state_holder["rows"])
                    if row_key(row, source.key_fields) == key
                ),
                None,
            )
            if (
                grid is None
                or grid.is_deleted
                or index is None
                or state_holder.get("grouped")
            ):
                ui.notify(
                    "This record is no longer in the report result.", type="warning"
                )
                return
            field = json.dumps(state_holder["row_key"])
            ui.run_javascript(f"""const api=getElement({grid.id}).api;
                api.forEachNode(n=>{{if(n.data[{field}]==={index}){{n.setSelected(true,true);api.ensureNodeVisible(n,'middle');}}}});""")

        source.locate = locate
        with host.layout():
            grid_box = ui.column().classes("w-full")

        def _refresh_group_fields(fields: list[str]) -> None:
            group_sel.set_options(
                fields, value=[f for f in group_sel.value or [] if f in fields]
            )
            gval_sel.set_options(
                fields, value=gval_sel.value if gval_sel.value in fields else None
            )

        def _param_values() -> dict[str, Any]:
            """Typed parameter values; blank optional prompts are left out.

            A custom query names its binds in the SQL text, so every declared
            parameter must be supplied there: blanks are bound as NULL.
            """
            raw = {name: inp.value for name, inp in param_inputs.items()}
            values = collect_params(report.params, raw)
            if report.source == "custom":
                for p in report.params:
                    values.setdefault(p.name, None)
            return values

        def _current_rows() -> list[dict[str, Any]]:
            return full_text_filter(
                state_holder["rows"], search.value or "", state_holder["fields"]
            )

        def _grouping() -> dict[str, Any]:
            group_by = list(group_sel.value or [])
            return dict(
                group_by=group_by or None,
                value_aggs=(
                    {gval_sel.value: gagg_sel.value}
                    if group_by and gval_sel.value
                    else {}
                ),
                sort_by=gsort_sel.value,
                descending=bool(gdesc.value),
            )

        def render_grid(rows: list[dict[str, Any]]) -> None:
            grid_box.clear()
            fields = state_holder["fields"]
            key = "__row__"
            while key in fields:  # never shadow a result column
                key += "_"
            state_holder.update(row_key=key, grouped=False)
            index_of = {id(r): i for i, r in enumerate(state_holder["rows"])}
            with grid_box:
                state_holder["grid"] = ui.aggrid(
                    {
                        "columnDefs": [
                            {"field": key, "hide": True},
                            *(
                                {
                                    "field": f,
                                    "sortable": True,
                                    "filter": True,
                                    "resizable": True,
                                }
                                for f in fields
                            ),
                        ],
                        "rowData": [
                            {**_display_row(r), key: index_of[id(r)]} for r in rows
                        ],
                        "defaultColDef": {"flex": 1, "minWidth": 110},
                        "rowSelection": "multiple",
                    }
                ).classes("w-full h-[55vh]")
            grid = state_holder["grid"]
            # A new grid starts without filters, sort or selection.
            source.column_filters, source.sort, source.selected_keys = (
                {},
                (),
                frozenset(),
            )
            grid.on(
                "filterChanged", lambda _e: grid_view_changed(grid), args=["source"]
            )
            grid.on("sortChanged", lambda _e: grid_view_changed(grid), args=["source"])
            grid.on(
                "selectionChanged", lambda _e: grid_view_changed(grid), args=["source"]
            )

        async def grid_view_changed(grid) -> None:
            """Mirror the browser grid's filter, sort and selection for the analysis."""
            if grid is not state_holder["grid"]:
                return  # an event from a grid that was replaced meanwhile
            source.column_filters = await grid.run_grid_method("getFilterModel") or {}
            columns = [
                c
                for c in await grid.run_grid_method("getColumnState") or []
                if c.get("sort")
            ]
            columns.sort(key=lambda c: c.get("sortIndex") or 0)
            source.sort = tuple(
                {"colId": c["colId"], "sort": c["sort"]} for c in columns
            )
            rows, key = state_holder["rows"], state_holder["row_key"]
            source.selected_keys = frozenset(
                k
                for k in (
                    row_key(rows[r[key]], source.key_fields)
                    for r in await grid.get_selected_rows()
                    if isinstance(r.get(key), int) and 0 <= r[key] < len(rows)
                )
                if k is not None
            )
            host.changed()

        def follow_reread(session) -> None:
            """Show rows the live analysis reread (a commit, or its timer)."""
            committed = session.committed
            if (
                committed is None
                or committed.rows is state_holder["rows"]
                or state_holder["loading"] is not None
            ):
                return
            changed = committed.rows != state_holder["rows"]
            same_shape = committed.fields == state_holder["fields"]
            state_holder["fields"], state_holder["rows"] = (
                committed.fields,
                committed.rows,
            )
            state_holder["truncated"] = committed.truncated
            if not changed:
                return
            status.set_text(
                f"{len(committed.rows)} rows · updated {datetime.now():%H:%M:%S}"
            )
            grid = state_holder["grid"]
            if same_shape and grid is not None and not state_holder["grouped"]:
                # Replace the rows in place: column filters, sort and scroll stay.
                key = state_holder["row_key"]
                shown = _current_rows()
                index_of = {id(r): i for i, r in enumerate(committed.rows)}
                grid.options["rowData"] = [
                    {**_display_row(r), key: index_of[id(r)]} for r in shown
                ]
                grid.update()
            else:
                with grid_box:
                    render(_current_rows())

        def render_grouped(rows: list[dict[str, Any]]) -> None:
            grid_box.clear()
            detail_fields = state_holder["fields"]
            options = _grouping()
            tree = group_with_subtotals(
                rows,
                options["group_by"] or [],
                options["value_aggs"],
                sort_by=options["sort_by"],
                descending=options["descending"],
            )
            flat = flatten_group_rows(tree, detail_fields)
            keys = group_row_keys(detail_fields)
            for r in flat:
                if keys["_group"] in r:
                    # Indent nested groups with em spaces.
                    r[keys["_group"]] = ("\u2003" * int(r[keys["_level"]])) + r[keys["_group"]]
            flat = [_display_row(r) for r in flat]
            col_defs: list[dict[str, Any]] = [
                {"headerName": "Group", "field": keys["_group"], "minWidth": 260}
            ]
            col_defs += [{"field": f, "resizable": True} for f in detail_fields]
            col_defs.append({"headerName": "Count", "field": keys["_count"], "maxWidth": 110})
            state_holder["grouped"] = True
            # The grouped display has no column filters, sort or selection.
            source.column_filters, source.sort, source.selected_keys = (
                {},
                (),
                frozenset(),
            )
            with grid_box:
                state_holder["grid"] = ui.aggrid(
                    {
                        "columnDefs": col_defs,
                        "rowData": flat,
                        "defaultColDef": {"flex": 1, "minWidth": 110},
                        ":getRowStyle": (
                            "params => !params.data ? null : "
                            f"(params.data.{keys['_type']} === 'subtotal' "
                            "? {fontWeight:'700', background:'#eef2f7'} : "
                            f"(params.data.{keys['_type']} === 'group' "
                            "? {fontWeight:'700'} : null))"
                        ),
                    }
                ).classes("w-full h-[55vh]")

        def render(rows: list[dict[str, Any]]) -> None:
            if group_sel.value:
                render_grouped(rows)
            else:
                render_grid(rows)

        def apply_grouping() -> None:
            if not state_holder["rows"]:
                ui.notify("Load the data first.", type="warning")
                return
            render(_current_rows())

        def clear_grouping() -> None:
            group_sel.value = []
            render(_current_rows())

        async def load() -> None:
            if state_holder["loading"] is not None:
                return  # a load is already running; Cancel stops it
            try:
                values = _param_values()
            except ValueError as exc:
                status.set_text(str(exc))
                return
            limit = int(limit_sel.value)
            # The live analysis rereads with the same parameters and limit.
            source.params, source.limit = values, limit
            token = CancelToken()
            state_holder["loading"] = token
            status.set_text("Loading…")
            load_btn.disable()
            cancel_btn.set_visibility(True)
            try:
                # The query runs in a worker thread so the page stays responsive;
                # it reads at most ``limit`` rows and can be cancelled.
                loaded = await run.io_bound(
                    lambda: load_report(
                        engine, metadata, report, values, limit=limit, cancel=token
                    )
                )
            except Cancelled:
                status.set_text(
                    "Loading cancelled. The rows shown are the previous ones."
                )
                return
            except Exception as exc:
                status.set_text("")
                ui.notify(f"Query error: {exc}", type="negative")
                return
            finally:
                state_holder["loading"] = None
                load_btn.enable()
                cancel_btn.set_visibility(False)
            if loaded is None:  # the application is shutting down
                return
            state_holder["fields"] = loaded.fields
            state_holder["rows"] = loaded.rows
            state_holder["truncated"] = loaded.truncated
            if loaded.truncated:
                status.set_text(
                    f"Showing the first {len(loaded.rows):,} rows; the query returns "
                    "more. Totals, charts and exports cover only the rows shown. "
                    "Narrow the report with parameters, or raise the row limit."
                )
                status.classes(replace="text-sm text-amber-700")
            else:
                status.set_text(f"{len(loaded.rows)} rows loaded.")
                status.classes(replace="text-sm text-gray-600")
            _refresh_group_fields(loaded.fields)
            render(_current_rows())
            if host.session is not None:
                await host.session.install(loaded)
            if wanted["analysis"]:
                # ``?analysis=<id>``: open that saved analysis on the first load.
                chosen, wanted["analysis"] = wanted["analysis"], ""
                await host.open_saved(chosen)

        def cancel_load() -> None:
            token = state_holder["loading"]
            if token is not None:
                token.cancel()

        def on_search() -> None:
            source.search = search.value or ""
            render(_current_rows())
            host.changed()

        search.on_value_change(lambda _e: on_search())
        wanted = {"analysis": analysis}

        def apply_saved_view(saved) -> None:
            """Show the search, filters, sort and selection saved with an analysis."""
            search.value = saved.search or ""
            source.search = search.value
            render(_current_rows())
            grid = state_holder["grid"]
            if grid is None or state_holder["grouped"]:
                host.changed()
                return
            rows, key = state_holder["rows"], state_holder["row_key"]
            keys = set(saved.selected_keys)
            selected = [
                index
                for index, row in enumerate(rows)
                if keys and row_key(row, source.key_fields) in keys
            ]
            apply_grid_view(grid, saved.column_filters, saved.sort, key, selected)

        host.apply_view = apply_saved_view

        def _capture_view() -> dict[str, Any]:
            return {
                "search": search.value or "",
                "group_by": list(group_sel.value or []),
                "value": gval_sel.value,
                "agg": gagg_sel.value,
                "sort": gsort_sel.value,
                "desc": bool(gdesc.value),
            }

        def _apply_view(cfg: dict[str, Any]) -> None:
            fields = state_holder["fields"]
            search.value = cfg.get("search", "")
            group_sel.value = [f for f in cfg.get("group_by", []) if f in fields]
            gval_sel.value = cfg.get("value") if cfg.get("value") in fields else None
            gagg_sel.value = cfg.get("agg", "sum")
            gsort_sel.value = cfg.get("sort", "caption")
            gdesc.value = bool(cfg.get("desc", False))
            if state_holder["rows"]:
                render(_current_rows())

        async def _shown_rows() -> list[dict[str, Any]] | None:
            """The rows the user is looking at, as exact server-side values.

            Plain grid: ask the browser which rows pass its column filters, in
            its sort order, and map them back by the hidden position column.
            Grouped view: the searched rows (grouping is applied by the writer).
            Returns ``None`` after telling the user why nothing can be exported.
            """
            if not state_holder["rows"]:
                ui.notify("Load the data first.", type="warning")
                return None
            grid = state_holder["grid"]
            if state_holder["grouped"] or grid is None:
                return _current_rows()
            try:
                shown = await grid.get_client_data(timeout=10, method="filtered_sorted")
            except TimeoutError:
                ui.notify(
                    "The grid did not answer. Try the export again.", type="warning"
                )
                return None
            rows, key = state_holder["rows"], state_holder["row_key"]
            return [
                rows[r[key]]
                for r in shown
                if isinstance(r.get(key), int) and 0 <= r[key] < len(rows)
            ]

        async def _snapshot(fmt: str) -> None:
            rows = await _shown_rows()
            if rows is None:
                return
            writer = write_html_snapshot if fmt == "html" else write_xlsx_snapshot
            loaded = len(state_holder["rows"])
            details = [("Rows", f"{len(rows):,} shown of {loaded:,} loaded")]
            if (search.value or "").strip():
                details.append(("Search", search.value.strip()))
            if len(rows) != len(_current_rows()):
                details.append(("Column filters", "Applied in the grid"))
            if state_holder["truncated"]:
                details.append(
                    (
                        "Row limit",
                        "The query has more rows than the row limit; only the rows "
                        "loaded are included.",
                    )
                )
            path = writer(
                definition["name"],
                state_holder["fields"],
                rows,
                details=details,
                **_grouping(),
            )
            ui.download(str(path))
            ui.notify(
                f"Snapshot of {len(rows)} rows saved: {path.name}", type="positive"
            )

        async def _export_csv() -> None:
            rows = await _shown_rows()
            if rows is None:
                return
            fields = state_holder["fields"]
            options = _grouping()
            if options["group_by"]:
                tree = group_with_subtotals(
                    rows,
                    options["group_by"],
                    options["value_aggs"],
                    sort_by=options["sort_by"],
                    descending=options["descending"],
                )
                rows = flatten_group_rows(tree, fields)
                keys = group_row_keys(fields)
                text = spreadsheet_csv(
                    ["Group", *fields, "Count"], [keys["_group"], *fields, keys["_count"]], rows
                )
            else:
                text = spreadsheet_csv(fields, fields, rows)
            ui.download(text.encode("utf-8-sig"), "report.csv")

        with ui.row().classes("gap-2"):
            load_btn = ui.button("Load data", icon="play_arrow", on_click=load).props(
                "color=primary"
            )
            host.button()
            cancel_btn = ui.button(
                "Cancel loading", icon="stop", on_click=cancel_load
            ).props("outline color=negative")
            cancel_btn.set_visibility(False)
            limit_sel = (
                ui.select(
                    {n: f"{n:,} rows" for n in REPORT_ROW_CHOICES},
                    value=DEFAULT_REPORT_ROWS,
                    label="Row limit",
                )
                .props("dense outlined")
                .classes("w-36")
                .tooltip("The report loads at most this many rows")
            )
            ui.button(
                "Views",
                icon="bookmark",
                on_click=lambda: open_views_dialog(
                    definition_id, _capture_view, _apply_view
                ),
            ).props("outline")
            ui.button("Export CSV", icon="download", on_click=_export_csv).props(
                "outline"
            ).tooltip("The rows shown, with text made safe for spreadsheets")
            ui.button(
                "Snapshot HTML",
                icon="html",
                on_click=lambda: _snapshot("html"),
            ).props("outline")
            ui.button(
                "Snapshot Excel",
                icon="grid_on",
                on_click=lambda: _snapshot("xlsx"),
            ).props("outline")
            ui.button(
                "Definition",
                icon="data_object",
                on_click=lambda: edit_definition_json(definition, ui.navigate.reload),
            ).props("flat").tooltip("Query, parameters and their defaults")

        # Load once the page is displayed, without delaying its first paint.
        ui.timer(0, load, once=True)


def _display_row(row: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``row`` for the browser grid.

    The grid receives JSON, whose numbers are floats. Amounts a float cannot
    hold exactly are sent as text so the digits on screen are the real ones;
    exports read the server-side rows and are unaffected.
    """
    return {key: plain_number(value) for key, value in row.items()}
