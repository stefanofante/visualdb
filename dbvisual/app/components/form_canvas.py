"""One renderer for saved form fields, read-only preview, and result blocks."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from nicegui import run, ui

from dbvisual.app.components.common import data_tag
from dbvisual.app.components.form_field import FormField
from dbvisual.app.form_layout_service import effective_layout, load_result_blocks
from dbvisual.app.form_service import FieldConfig
from dbvisual.app.numeric import browser_value
from dbvisual.i18n import t as tr

CSS = """
.dbv-form-canvas{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:12px;width:100%;align-items:start}
.dbv-form-block{grid-column:var(--column)/span var(--width);grid-row:var(--row);min-width:0;overflow-wrap:anywhere}
.dbv-form-block .q-field{width:100%;min-width:0}.dbv-form-block .q-field__label{white-space:normal;overflow-wrap:anywhere}
.dbv-form-block .q-btn__content{white-space:normal}.dbv-form-summary{font-size:clamp(1.3rem,3vw,2rem);font-variant-numeric:tabular-nums}
@media(max-width:640px){.dbv-form-canvas{display:flex;flex-direction:column}.dbv-form-block{width:100%}.dbv-form-block .q-field__control{min-height:54px}}
"""


def canvas_cell(element):
    return data_tag(
        ui.column()
        .classes("dbv-form-block w-full gap-2")
        .style(
            f"--column:{element.column + 1};--width:{element.width};--row:{element.row + 1}"
        ),
        "data-form-element",
        element.id,
    )


def render_fields(
    model,
    record,
    view,
    column_types,
    *,
    preview=False,
    is_new=False,
    options=None,
    on_change=None,
    attachments=None,
    record_key="",
    app_id=0,
):
    """Return field widgets and data-block slots without rebuilding any database state."""
    ui.add_css(CSS)
    configured = {field.field: field for field in model.fields}
    fields, slots = {}, {}
    with ui.element("div").classes("dbv-form-canvas"):
        for element in sorted(effective_layout(model), key=lambda e: (e.row, e.column)):
            with canvas_cell(element) as slot:
                slots[element.id] = slot
                if element.kind == "section":
                    ui.label(element.label or "Section").classes(
                        "text-lg font-semibold border-b w-full py-2"
                    )
                elif element.kind == "field":
                    config = configured.get(
                        element.field, FieldConfig(field=element.field)
                    ).model_copy(deep=True)
                    config.label = element.label or config.label or config.field
                    widget = FormField(
                        config,
                        editable=not preview
                        and not config.read_only
                        and element.field in view.writable_fields(is_new),
                        col_type=column_types.get(element.field, ""),
                        options=options(config) if options else [],
                        on_change=on_change,
                        attachments=attachments,
                        record_key=record_key,
                        app_id=app_id,
                    )
                    widget.value = record.get(element.field)
                    fields[element.field] = widget
    return fields, slots


class ResultForm:
    """Mounted filter and result controls; language changes never call refresh."""

    def __init__(self, model, state, *, slots=None, preview=False):
        self.model, self.state, self.preview = model, state, preview
        self.inputs, self.containers, self.results = {}, {}, []
        self.busy, self.pending = False, False
        self.closed = False
        self.selections, self.selection_history = {}, []
        self._displayed_selections = None
        self.elements = sorted(effective_layout(model), key=lambda e: (e.row, e.column))
        ui.add_css(CSS)
        if slots is None:
            with ui.element("div").classes("dbv-form-canvas"):
                slots = {}
                for element in self.elements:
                    with canvas_cell(element) as slot:
                        slots[element.id] = slot
                        if element.kind == "section":
                            ui.label(element.label or "Section").classes(
                                "text-lg font-semibold border-b w-full py-2"
                            )
        for element in self.elements:
            slot = slots.get(element.id)
            if slot is None:
                continue
            with slot:
                if element.kind == "filter":
                    if element.filter_type == "choice":
                        choices = {"": tr("form_canvas.all_6a7208")}
                        if element.default is not None and element.default != "":
                            choices[element.default] = str(element.default)
                        widget = ui.select(
                            choices,
                            value=element.default if element.default is not None else "",
                            label=element.label or element.field,
                        )
                    else:
                        widget = ui.input(
                            element.label or element.field,
                            value="" if element.default is None else str(element.default)
                        )
                        if element.filter_type == "date":
                            widget.props('placeholder="YYYY-MM-DD"')
                    data_tag(widget.classes("w-full"), "data-form-filter", element.id)
                    widget.on_value_change(self.changed)
                    self.inputs[element.id] = widget
                elif element.kind in {"summary", "chart", "table"}:
                    self.containers[element.id] = ui.column().classes("w-full gap-2")
        self.selection_panel = ui.row().classes("w-full items-center order-first")
        self.error = ui.label("").props('role="status"').classes("text-negative")

        self.cancel = None
        self.last = ""
        self.stale = False
        self.periodic = None
        self.publication_timer = None
        self.publication = None
        self.tab = getattr(ui.context.client, "workspace_tab", None)
        self.status = ui.label("").props("role=status").classes("text-xs")
        if self.containers:
            with ui.row().classes("items-center gap-1"):
                ui.button(
                    tr("workspace.refresh_now"), icon="refresh", on_click=self.changed
                ).props("outline dense")
                ui.button(
                    tr("workspace.snapshot"), icon="download", on_click=self.export
                ).props("flat dense")
                if (
                    len(
                        {
                            e.source_definition_id
                            for e in self.elements
                            if e.kind in {"summary", "chart", "table"}
                        }
                    )
                    > 1
                ):
                    ui.label(tr("workspace.separate_reads")).classes("text-xs")
            if model.refresh_seconds and not preview:
                self.periodic = ui.timer(model.refresh_seconds, self.tick)
            if not preview:
                from dbvisual.app.publication_changes import Watch, sources

                publication = self.publication = Watch(sources(self.elements, state), state)
                if publication.ids:
                    async def update_publication():
                        if self.inactive():
                            self.close()
                        elif not self.busy and await run.io_bound(publication.poll):
                            await self.changed()

                    self.publication_timer = ui.timer(1.0, update_publication)
            ui.context.client.on_delete(self.close)
            if self.tab:
                self.tab.closing.add(self)

    def close(self):
        self.closed = True
        self.pending = False
        if self.cancel:
            self.cancel.cancel()
        if self.periodic:
            self.periodic.cancel()
        if self.publication_timer:
            self.publication_timer.cancel()

    def inactive(self):
        return (
            self.closed
            or self.error.is_deleted
            or (self.tab and self.tab not in self.tab.owner.tabs)
        )

    async def tick(self):
        if self.inactive():
            self.close()
            return
        if self.busy or (self.tab and self.tab.owner.active is not self.tab):
            return
        try:
            if await ui.run_javascript(
                "!document.hidden && (!window.frameElement || !!window.frameElement.getClientRects().length)",
                timeout=1,
            ):
                await self.refresh()
        except TimeoutError:
            pass

    def export(self):
        if self.results:
            from dbvisual.app.indicators import export_snapshot

            ui.download(
                export_snapshot(self.results, self.last, self.stale or self.busy),
                "dashboard.json",
            )

    async def select_point(self, result, index):
        from dbvisual.app.dashboard import link_values
        # A visible point still identifies its own rows during a refresh.
        # changed() queues the new filter and discards the superseded read.
        if self.stale or not any(result is r for r in self.results):
            return
        selected = link_values(result, index)
        if selected:
            self.selection_history = [*self.selection_history[-19:], self.selections]
            self.selections = {**self.selections, result.element.id: selected}
            await self.changed()

    async def clear_links(self):
        self.selection_history.append(self.selections)
        self.selections = {}
        await self.changed()

    async def undo_links(self):
        if self.selection_history:
            self.selections = self.selection_history.pop()
            await self.changed()

    async def changed(self, _=None):
        if self.busy:
            self.pending = True
            return
        await self.refresh()

    async def refresh(self):
        if self.inactive() or self.busy:
            return
        self.busy = True
        self.status.set_text(f"{self.last} · {tr('workspace.reading')}")
        try:
            values = {key: widget.value for key, widget in self.inputs.items()}
            from dbvisual.core.rowstream import CancelToken
            self.cancel = CancelToken()
            if self.publication:
                await self.publication.prime()
            results = await run.io_bound(
                load_result_blocks, self.model, values, self.state, self.cancel, self.selections
            )
            if results is None or self.inactive():
                return
            if self.pending:
                self.pending = False
                self.busy = False
                return await self.refresh()
            self.error.set_text("")
            self.results = results
            self.render()
            self.stale = False
            self.last = datetime.now().astimezone().isoformat(timespec="seconds")
            self.status.set_text(f"{tr('workspace.last')} · {self.last}")
            for element in self.elements:
                widget = self.inputs.get(element.id)
                if widget is None or element.filter_type != "choice":
                    continue
                options = {"": tr("form_canvas.all_6a7208")}
                for result in results:
                    for row in result.all_rows or result.rows:
                        value = row.get(element.field)
                        if value is not None:
                            options[value] = str(value)
                # Preserve choices outside the current filter result as well.
                options = {
                    **(widget.options if isinstance(widget.options, dict) else {}),
                    **options,
                }
                widget.set_options(options, value=widget.value)
        except Exception as exc:
            if not self.inactive():
                self.stale = True
                self.status.set_text(f"{self.last} · {tr('workspace.stale')}")
                self.error.set_text(
                    tr(
                        "form_canvas.the_form_results_could_not_be_loaded_bfed43",
                        exc=exc,
                    )
                )
        finally:
            self.busy = False
        if self.pending:
            self.pending = False
            await self.refresh()

    def render_selections(self):
        # Selection actions replace the dictionary. A timer refresh keeps
        # the same dictionary and must leave the focused control mounted.
        if self._displayed_selections is self.selections:
            return
        self.selection_panel.clear()
        with self.selection_panel:
            for origin, mappings in self.selections.items():
                for target, (field, values) in mappings.items():
                    labels = ", ".join(map(str, values))
                    ui.chip(f"{origin} → {target} · {field} = {labels}")
            if self.selections:
                ui.button(tr("dash.clear"), on_click=self.clear_links).props(
                    "outline no-caps data-testid=dashboard-clear"
                )
            if self.selection_history:
                ui.button(tr("dash.undo"), on_click=self.undo_links).props("flat no-caps")
        self._displayed_selections = self.selections

    def render(self):
        from dbvisual.app.components.chart_details import show_data, show_point

        self.render_selections()
        for result in self.results:
            container = self.containers[result.element.id]
            container.clear()
            with container:
                element = result.element
                ui.label(element.label or element.field or element.kind).classes(
                    "font-semibold"
                )
                ui.label(
                    tr(
                        "form_canvas.source_result_source_name_5f8cf8",
                        result_source_name=result.source_name,
                    )
                ).classes("text-xs text-gray-500")
                data_tag(
                    ui.label(
                        tr(
                            "form_canvas.len_result_rows_rows_after_filters_result_6af7fd",
                            len_result_rows=len(result.rows),
                            result_loaded=result.loaded,
                        )
                    ).classes("text-xs"),
                    "data-form-scope",
                    element.id,
                )
                ui.label(result.read_at[11:23]).classes("text-xs opacity-70").tooltip(result.read_at)
                if result.truncated:
                    ui.label(tr("designer.partial")).classes("text-amber-800 text-sm")
                if element.kind == "summary":
                    value = (
                        element.indicator.format(result.value)
                        if element.indicator
                        else (
                            str(tr("workspace.no_data"))
                            if result.value is None
                            else format(result.value, "f")
                            if isinstance(result.value, Decimal)
                            else str(result.value)
                        )
                    )
                    label = data_tag(
                        ui.label(value).classes("dbv-form-summary cursor-pointer"),
                        "data-form-summary",
                        element.id,
                    )
                    label.props("role=button tabindex=0").on(
                        "click", lambda r=result: self.show_rows(r)
                    ).on("keydown.enter", lambda r=result: self.show_rows(r))
                    if result.reading:
                        from dbvisual.app.components.indicator import render_indicator

                        render_indicator(result, lambda r=result: self.show_rows(r))
                        if result.reading.coverage:
                            ui.label(tr("dash."+result.reading.coverage)).classes("text-warning")
                        if result.reading.contributions or result.reading.bases:
                            ui.button(tr("dash.title"),icon="difference",on_click=lambda r=result:self.explain(r)).props("outline no-caps data-testid=dashboard-explain")
                    ui.label(
                        tr(
                            "form_canvas.element_aggregation_element_field_len_result_rows_fd5dd9",
                            element_aggregation=tr("m.title") if result.metric_name else element.aggregation,
                            element_field=result.metric_name or element.field,
                            len_result_rows_result_excluded=len(
                                result.reading.current
                                if result.reading
                                else result.rows
                            )
                            - result.excluded,
                            result_excluded=result.excluded,
                        )
                    ).classes("text-xs")
                    if result.analysis:
                        for formula in result.analysis.formulas:
                            if formula.name == element.field:
                                ui.label(
                                    f"{formula.name} = {formula.expression}"
                                ).classes("text-xs font-mono")
                    ui.button(
                        tr("designer.source_rows"),
                        on_click=lambda r=result: self.show_rows(r),
                    ).props("flat size=sm")
                elif element.kind == "table":
                    data_tag(
                        ui.aggrid(
                            {
                                "columnDefs": [
                                    {"field": field, "filter": True, "sortable": True}
                                    for field in result.fields
                                ],
                                "rowData": [
                                    {
                                        field: browser_value(value)
                                        for field, value in row.items()
                                    }
                                    for row in result.rows
                                ],
                                "suppressFieldDotNotation": True,
                                "pagination": True,
                                "paginationPageSize": 20,
                                "defaultColDef": {"flex": 1, "minWidth": 130},
                            }
                        ).classes("w-full h-72"),
                        "data-form-detail",
                        element.id,
                    )
                elif element.kind == "chart":
                    chart = data_tag(
                        ui.echart(result.plot.option).classes("w-full h-80"),
                        "data-form-chart",
                        element.id,
                    )

                    async def clicked(event, r=result):
                        data = (
                            event.args.get("data")
                            if isinstance(event.args, dict)
                            else None
                        )
                        if isinstance(data, dict) and isinstance(
                            data.get("dbvPoint"), int
                        ):
                            if r.element.link_field and r.element.link_targets:
                                await self.select_point(r, data["dbvPoint"])
                                return
                            show_point(
                                r.plot,
                                getattr(r, "chart_data", r.revision),
                                r.analysis,
                                data["dbvPoint"],
                                source=r.source_name,
                            )

                    chart.on("componentClick", clicked, ["data"])
                    for line in result.plot.context:
                        ui.label(line).classes("text-xs")
                    ui.button(
                        tr("analysis_view.show_chart_data_b2ee09"),
                        on_click=lambda r=result: show_data(
                            r.plot, getattr(r,"chart_data",r.revision), r.analysis, source=r.source_name
                        ),
                    ).props("flat size=sm")
                    ui.button(
                        tr("designer.source_rows"),
                        on_click=lambda r=result: self.show_rows(r),
                    ).props("flat size=sm")

    def explain(self, result):
        from dbvisual.app.components.chart_details import data_table
        reading = result.reading
        with ui.dialog() as dialog, ui.card().classes("w-[860px] max-w-full"):
            ui.label(tr("dash.title")).classes("text-xl")
            config = result.element.indicator
            ui.label(f"{result.source_name} · {result.read_at}").classes("text-xs")
            ui.label(
                f"{config.format(reading.reference)} → {config.format(reading.value)}"
                f" · Δ {config.format(reading.delta)}"
            )
            if reading.points_delta is not None:
                ui.label(f"{tr('dash.points')} · {reading.points_delta:+.{config.precision}f}")
            titles = {
                "key": tr("m.key"),
                "previous": tr("dash.before"),
                "current": tr("dash.after"),
                "state": tr("wc.status"),
                "delta": "Δ",
            }
            data_table([
                {str(titles.get(k,k)): tr("dash."+v) if k=="state" and v else v
                 for k,v in item.items()}
                for item in (reading.contributions or reading.bases)
            ])
            ui.button(tr("designer.source_rows"),on_click=lambda:self.show_rows(result)).props("outline")
        dialog.open()

    def show_rows(self, result):
        from dbvisual.app.components.chart_details import data_table

        with ui.dialog() as dialog, ui.card().classes("w-[1100px] max-w-full gap-2"):
            ui.label(tr("form_canvas.source_rows_34fa11")).classes(
                "text-lg font-semibold"
            )
            ui.label(
                tr(
                    "form_canvas.source_result_source_name_5f8cf8",
                    result_source_name=result.source_name,
                )
            )
            ui.label(
                tr(
                    "form_canvas.len_result_rows_rows_after_filters_result_6af7fd",
                    len_result_rows=len(result.rows),
                    result_loaded=result.loaded,
                )
            )
            ui.label(result.read_at).classes("text-xs")
            ui.label(
                " · ".join(
                    f"{key} = {value}"
                    for key, value in result.filters["params"].items()
                )
            )
            for field, op, v in result.filters["controls"]:
                if v is not None and v != "":
                    ui.label(f"{field} {op} {v}")
            for name, expr in result.expressions.items():
                ui.label(f"{name} = {expr}").classes("font-mono")
            if result.element.kind == "summary":
                ui.label(
                    f"{result.metric_name} · {result.value}" if result.metric_name else f"{result.element.aggregation}({result.element.field}) · {result.value}"
                )
            if result.calculation:
                with ui.expansion(tr("m.title")).classes("w-full"):
                    data_table([{"key":k, "value":v, "status":s} for k,v,s in result.calculation.details])
            data_table(
                result.reading.current if result.reading else result.rows,
                columns=result.fields,
            )
            if result.reading and result.reading.baseline:
                ui.label(tr("workspace.target"))
                data_table(result.reading.baseline, columns=result.fields)
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
        dialog.open()
