"""One renderer for saved form fields, read-only preview, and result blocks."""

from __future__ import annotations

from dbvisual.i18n import t as tr

from decimal import Decimal

from nicegui import ui
from dbvisual.app.components.common import data_tag

from dbvisual.app.components.editor_busy import editor_io
from dbvisual.app.components.form_field import FormField
from dbvisual.app.form_layout_service import effective_layout, load_result_blocks
from dbvisual.app.form_service import FieldConfig
from dbvisual.app.numeric import plain_number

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
                            value=element.default or "",
                            label=element.label or element.field,
                        )
                    else:
                        widget = ui.input(
                            element.label or element.field, value=element.default or ""
                        )
                        if element.filter_type == "date":
                            widget.props('placeholder="YYYY-MM-DD"')
                    data_tag(widget.classes("w-full"), "data-form-filter", element.id)
                    widget.on_value_change(self.changed)
                    self.inputs[element.id] = widget
                elif element.kind in {"summary", "chart", "table"}:
                    self.containers[element.id] = ui.column().classes("w-full gap-2")
        self.error = ui.label("").props('role="status"').classes("text-negative")

    async def changed(self, _=None):
        if self.busy:
            self.pending = True
            return
        await self.refresh()

    async def refresh(self):
        if self.closed or self.error.is_deleted:
            return
        self.busy = True
        try:
            values = {key: widget.value for key, widget in self.inputs.items()}
            results = await editor_io(
                load_result_blocks, self.model, values, self.state
            )
            if results is None or self.closed or self.error.is_deleted:
                return
            self.error.set_text("")
            self.results = results
            self.render()
            for element in self.elements:
                widget = self.inputs.get(element.id)
                if widget is None or element.filter_type != "choice":
                    continue
                options = {"": "All"}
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
            if not self.error.is_deleted:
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

    def render(self):
        from dbvisual.app.components.chart_details import show_data, show_point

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
                if result.truncated:
                    ui.label(tr("designer.partial")).classes("text-amber-800 text-sm")
                if element.kind == "summary":
                    value = (
                        format(result.value, "f")
                        if isinstance(result.value, Decimal)
                        else str(result.value)
                    )
                    data_tag(
                        ui.label(value).classes("dbv-form-summary"),
                        "data-form-summary",
                        element.id,
                    )
                    ui.label(
                        tr(
                            "form_canvas.element_aggregation_element_field_len_result_rows_fd5dd9",
                            element_aggregation=element.aggregation,
                            element_field=element.field,
                            len_result_rows_result_excluded=len(result.rows)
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
                                        field: plain_number(value)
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

                    def clicked(event, r=result):
                        data = (
                            event.args.get("data")
                            if isinstance(event.args, dict)
                            else None
                        )
                        if isinstance(data, dict) and isinstance(
                            data.get("dbvPoint"), int
                        ):
                            show_point(
                                r.plot,
                                r.revision,
                                r.analysis,
                                data["dbvPoint"],
                                source=r.source_name,
                            )

                    chart.on("click", clicked)
                    for line in result.plot.context:
                        ui.label(line).classes("text-xs")
                    ui.button(
                        tr("analysis_view.show_chart_data_b2ee09"),
                        on_click=lambda r=result: show_data(
                            r.plot, r.revision, r.analysis, source=r.source_name
                        ),
                    ).props("flat size=sm")
                    ui.button(
                        tr("designer.source_rows"),
                        on_click=lambda r=result: self.show_rows(r),
                    ).props("flat size=sm")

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
            data_table(result.rows, columns=result.fields)
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
        dialog.open()
