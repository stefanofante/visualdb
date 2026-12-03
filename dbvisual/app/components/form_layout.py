"""Drag, keyboard, and property editing of ordinary saved form definitions."""

from __future__ import annotations

from dbvisual.i18n import t as tr

from nicegui import ui
from dbvisual.app.components.common import data_tag

from dbvisual.app.components.editor_busy import editor_io
from dbvisual.app.form_layout_service import (
    add_element,
    effective_layout,
    move_element,
    source_definition,
    synchronize_fields,
)
from dbvisual.app.form_service import layout_rows
from dbvisual.app.state import get_state

__all__ = ["edit_layout", "layout_rows"]

CSS = """
.dbv-designer{display:grid;grid-template-columns:minmax(160px,210px) minmax(0,1fr) minmax(220px,300px);gap:12px;width:100%;align-items:start}
.dbv-designer-canvas{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));grid-auto-rows:minmax(104px,auto);gap:8px;min-height:400px;padding:12px;border:2px dashed #94a3b8;background:#f8fafc;min-width:0}
.dbv-designer-element{grid-column:var(--column)/span var(--width);grid-row:var(--row);position:relative;min-width:0;min-height:104px;overflow-wrap:anywhere;padding:10px;border:1px solid #94a3b8;border-radius:6px;background:white;cursor:grab}
.dbv-designer-element.selected{outline:2px solid #2563eb}.dbv-designer-element:focus{outline:3px solid #2563eb}.dbv-resize-handle{position:absolute;right:0;bottom:0;width:20px;height:20px;cursor:ew-resize;background:linear-gradient(135deg,transparent 50%,#64748b 50%)}
.dbv-designer .q-btn__content{white-space:normal;overflow-wrap:anywhere}.dbv-designer .q-field{min-width:0;width:100%}
@media(max-width:950px){.dbv-designer{grid-template-columns:160px minmax(0,1fr)}.dbv-designer-properties{grid-column:1/-1}}
@media(max-width:640px){.dbv-designer{display:flex;flex-direction:column}.dbv-designer-palette,.dbv-designer-properties,.dbv-designer-canvas{width:100%}.dbv-designer-canvas{min-height:350px}.dbv-designer-element{font-size:12px}}
.body--dark .dbv-designer-canvas{background:#18202e}.body--dark .dbv-designer-element{background:#24354a}
"""


class FormDesigner:
    def __init__(self, definition, model):
        self.definition, self.original = definition, model
        self.draft = model.model_copy(deep=True)
        self.draft.layout = effective_layout(model)
        self.selected = self.draft.layout[0].id if self.draft.layout else None
        self.state = get_state()
        ui.add_css(CSS)
        self.sources = {
            None: tr("designer.main_query"),
            **{
                d["id"]: d["name"]
                for d in self.state.store.list_definitions()
                if d["kind"] in {"sheet", "report"}
            },
        }
        with (
            ui.dialog().props(
                'maximized persistent data-testid="form-designer"'
            ) as self.dialog,
            ui.card().classes("w-full h-full gap-3 overflow-auto"),
        ):
            with ui.row().classes("w-full items-center justify-between flex-wrap"):
                ui.label(tr("designer.title")).classes("text-xl font-bold")
                ui.label(definition["name"]).classes("font-semibold")
                with ui.row().classes("gap-2"):
                    ui.button(
                        tr("designer.preview"), icon="visibility", on_click=self.preview
                    ).props("outline")
                    ui.button(
                        tr("designer.save_layout"), icon="save", on_click=self.save
                    ).props("color=primary")
                    ui.button(tr("common.cancel"), on_click=self.dialog.close).props(
                        "flat"
                    )
            ui.label(
                tr("form_layout.drag_fields_onto_the_page_select_an_db0049")
            ).classes("text-sm")
            with ui.element("div").classes("dbv-designer"):
                with ui.column().classes("dbv-designer-palette w-full gap-2"):
                    ui.label(tr("designer.fields")).classes("font-semibold")
                    for column in model.spec.columns:
                        field = column.alias or column.name
                        button = (
                            ui.button(
                                field,
                                on_click=lambda field=field: self.add_field(field),
                            )
                            .props('outline no-caps draggable="true"')
                            .classes("w-full")
                        )
                        data_tag(button, "data-designer-field", field)
                        import json

                        button.on(
                            "dragstart",
                            js_handler=f"e=>e.dataTransfer.setData('application/dbvisual',JSON.stringify({json.dumps({'type': 'field', 'field': field})}))",
                        )
                    ui.separator()
                    ui.number(
                        tr("form_layout.c339044bed00"),
                        value=model.source_limit,
                        min=1,
                        max=200000,
                        precision=0,
                        on_change=lambda event: setattr(
                            self.draft, "source_limit", int(event.value or 50000)
                        ),
                    ).classes("w-full")
                    for kind, label in [
                        ("section", "Section"),
                        ("filter", "Filter"),
                        ("summary", "Summary"),
                        ("table", "Detail table"),
                        ("chart", "Chart"),
                    ]:
                        ui.button(
                            label, on_click=lambda kind=kind: self.add_block(kind)
                        ).props("outline no-caps").classes("w-full")
                self.canvas = (
                    ui.element("div")
                    .classes("dbv-designer-canvas")
                    .props('aria-label="Page layout" data-testid="designer-canvas"')
                )
                self.properties = ui.column().classes(
                    "dbv-designer-properties w-full gap-2"
                )
            self.error = ui.label("").props('role="status"').classes("text-negative")
        self.canvas.on("dragover", js_handler="e=>e.preventDefault()")
        self.canvas.on(
            "drop",
            js_handler="""e=>{e.preventDefault();const raw=e.dataTransfer.getData('application/dbvisual');if(!raw)return;const d=JSON.parse(raw),r=e.currentTarget.getBoundingClientRect();d.column=Math.max(0,Math.min(11,Math.floor((e.clientX-r.left-12)/(r.width-24)*12)));d.row=Math.max(0,Math.floor((e.clientY-r.top-12)/112));e.currentTarget.dispatchEvent(new CustomEvent('designer-drop',{detail:d,bubbles:true}));}""",
        )
        self.canvas.on("designer-drop", self.drop, args=["detail"])
        self.canvas.on("designer-resize", self.resize, args=["detail"])
        self.render()

    def element(self):
        return next((e for e in self.draft.layout if e.id == self.selected), None)

    def add_field(self, field):
        if self.draft.mode == "results":
            self.selected = add_element(
                self.draft, "summary", field=field, label=field, width=6
            ).id
            self.render()
            return
        existing = next(
            (e for e in self.draft.layout if e.kind == "field" and e.field == field),
            None,
        )
        if existing:
            self.selected = existing.id
        else:
            config = next((f for f in self.draft.fields if f.field == field), None)
            self.selected = add_element(
                self.draft,
                "field",
                field=field,
                label=config.label if config else "",
                width=6,
            ).id
        self.render()

    def add_block(self, kind):
        field = next((c.alias or c.name for c in self.draft.spec.columns), "")
        properties = {
            "label": {
                "section": str(tr("designer.section")),
                "filter": str(tr("designer.filter")),
                "summary": str(tr("designer.summary")),
                "table": str(tr("designer.table")),
                "chart": str(tr("designer.chart")),
            }[kind]
        }
        if kind in {"filter", "summary"}:
            properties["field"] = field
        self.selected = add_element(self.draft, kind, **properties).id
        self.render()

    def drop(self, event):
        data = event.args["detail"]
        if data.get("type") == "field":
            field = data.get("field")
            if field not in {c.alias or c.name for c in self.draft.spec.columns}:
                return
            self.add_field(field)
        elif data.get("id") in {e.id for e in self.draft.layout}:
            self.selected = data["id"]
        else:
            return
        move_element(
            self.draft,
            self.selected,
            row=int(data.get("row", 0)),
            column=int(data.get("column", 0)),
        )
        self.render()

    def resize(self, event):
        data = event.args["detail"]
        if data.get("id") not in {e.id for e in self.draft.layout}:
            return
        self.selected = data["id"]
        self.move(width=int(data.get("width", 6)))

    def move(self, row=0, column=0, width=None):
        element = self.element()
        if element:
            move_element(
                self.draft,
                element.id,
                row=element.row + row,
                column=element.column + column,
                width=width,
            )
            # Keep keyboard focus and the active card mounted during repeated
            # arrow presses. Moving a block must not drop subsequent key events.
            by_id = {e.id: e for e in self.draft.layout}
            for card in self.canvas.default_slot.children:
                current = by_id.get(card._props.get("data-designer-element"))
                if current:
                    card.style(
                        f"--column:{current.column + 1};--width:{current.width};--row:{current.row + 1}"
                    )

    def focus_selected(self):
        for card in self.canvas.default_slot.children:
            if card._props.get("data-designer-element") == self.selected:
                ui.run_javascript(
                    f"requestAnimationFrame(()=>getHtmlElement({card.id})?.focus({{preventScroll:true}}))"
                )

    def key(self, event, element):
        self.selected = element.id
        key, shift = event.args.get("key"), event.args.get("shiftKey")
        if key == "ArrowLeft":
            self.move(width=max(1, element.width - 1)) if shift else self.move(
                column=-1
            )
        elif key == "ArrowRight":
            self.move(width=min(12, element.width + 1)) if shift else self.move(
                column=1
            )
        elif key == "ArrowUp":
            self.move(row=-1)
        elif key == "ArrowDown":
            self.move(row=1)

    def render(self):
        import json

        self.canvas.clear()
        with self.canvas:
            if not self.draft.layout:
                ui.label(
                    tr("form_layout.drag_a_field_here_or_choose_a_853362")
                ).classes("col-span-12 text-gray-500")
            for element in sorted(self.draft.layout, key=lambda e: (e.row, e.column)):
                with data_tag(
                    ui.element("div")
                    .classes(
                        "dbv-designer-element"
                        + (" selected" if element.id == self.selected else "")
                    )
                    .style(
                        f"--column:{element.column + 1};--width:{element.width};--row:{element.row + 1}"
                    )
                    .props('draggable="true" tabindex="0"  role="group"'),
                    "data-designer-element",
                    element.id,
                ) as card:
                    ui.label(element.label or element.field or element.kind).classes(
                        "font-semibold"
                    )
                    if element.kind == "field":
                        ui.label(
                            tr(
                                "form_layout.field_element_field_8a885a",
                                element_field=element.field,
                            )
                        ).classes("text-xs")
                    elif element.kind != "section":
                        ui.label(
                            tr(
                                "form_layout.source_self_sources_get_element_source_definiti_1d5321",
                                self_sources_get_element_source_definiti=self.sources.get(
                                    element.source_definition_id, "Unavailable"
                                ),
                            )
                        ).classes("text-xs")
                        if element.field:
                            ui.label(
                                f"{element.aggregation}({element.field})"
                                if element.kind == "summary"
                                else element.field
                            ).classes("text-xs")
                    handle = (
                        ui.element("span")
                        .classes("dbv-resize-handle")
                        .props('role="separator" aria-label="Resize element"')
                    )
                    handle.on(
                        "pointerdown",
                        js_handler=f"""e=>{{e.preventDefault();e.stopPropagation();const canvas=e.currentTarget.closest('.dbv-designer-canvas'),card=e.currentTarget.parentElement,start=e.clientX,span={element.width},step=(canvas.clientWidth-24)/12;const up=ev=>{{document.removeEventListener('pointerup',up);canvas.dispatchEvent(new CustomEvent('designer-resize',{{detail:{{id:{json.dumps(element.id)},width:Math.max(1,Math.min(12,span+Math.round((ev.clientX-start)/step))) }},bubbles:true}}));}};document.addEventListener('pointerup',up);}}""",
                    )
                card.on("click", lambda _, id=element.id: self.select(id))
                card.on(
                    "keydown",
                    lambda event, e=element: self.key(event, e),
                    args=["key", "shiftKey"],
                )
                card.on(
                    "keydown",
                    js_handler="e=>{if(e.key.startsWith('Arrow'))e.preventDefault()}",
                )
                card.on(
                    "dragstart",
                    js_handler=f"e=>e.dataTransfer.setData('application/dbvisual',JSON.stringify({json.dumps({'type': 'element', 'id': element.id})}))",
                )
        self.render_properties()

    def select(self, id):
        self.selected = id
        self.render()
        self.focus_selected()

    def update(self, property, value):
        element = self.element()
        if element is not None:
            setattr(element, property, value)
            if property == "source_definition_id":
                element.analysis_id = None
            if property in {"source_definition_id", "analysis_id", "filter_type"}:
                self.render()
            else:
                # Keep the active input mounted while typing; update the canvas caption.
                for card in self.canvas.default_slot.children:
                    if card._props.get("data-designer-element") == element.id:
                        for label in card.default_slot.children:
                            if isinstance(label, ui.label):
                                label.set_text(
                                    element.label or element.field or element.kind
                                )
                                break

    def render_properties(self):
        self.properties.clear()
        with self.properties:
            ui.label(tr("designer.properties")).classes("font-semibold")
            element = self.element()
            if element is None:
                ui.label(tr("form_layout.select_an_element_on_the_page_6955c8"))
                return
            ui.input(
                tr("designer.label"),
                value=element.label,
                on_change=lambda event: self.update("label", event.value),
            ).classes("w-full")
            with ui.row().classes("gap-1 flex-wrap"):
                for label, kwargs in [
                    ("Move left", {"column": -1}),
                    ("Move right", {"column": 1}),
                    ("Move up", {"row": -1}),
                    ("Move down", {"row": 1}),
                ]:
                    ui.button(
                        label, on_click=lambda kwargs=kwargs: self.move(**kwargs)
                    ).props("outline size=sm")
                ui.button(
                    tr("designer.narrower"),
                    on_click=lambda: self.move(width=max(1, self.element().width - 1)),
                ).props("outline size=sm")
                ui.button(
                    tr("designer.wider"),
                    on_click=lambda: self.move(width=min(12, self.element().width + 1)),
                ).props("outline size=sm")
            if element.kind in {"summary", "chart", "table"}:
                ui.select(
                    {
                        "main": self.sources[None],
                        **{
                            key: value
                            for key, value in self.sources.items()
                            if key is not None
                        },
                    },
                    value=element.source_definition_id
                    if element.source_definition_id is not None
                    else "main",
                    label=tr("form_layout.data_source_ffb77d"),
                    on_change=lambda event: self.update(
                        "source_definition_id",
                        None if event.value == "main" else event.value,
                    ),
                ).classes("w-full")
                try:
                    source_name, source = source_definition(
                        self.draft, element, self.state
                    )
                    ui.label(
                        tr(
                            "form_layout.source_source_name_ec2fc6",
                            source_name=source_name,
                        )
                    ).classes("text-xs")
                    fields = (
                        [c.alias or c.name for c in source.spec.columns]
                        if source.spec
                        else []
                    )
                    analyses = {a.id: a.name for a in source.analyses}
                    if analyses:
                        ui.select(
                            analyses,
                            value=element.analysis_id,
                            label=tr("form_layout.saved_analysis_9a6658"),
                            clearable=True,
                            on_change=lambda event: self.update(
                                "analysis_id", event.value
                            ),
                        ).classes("w-full")
                    for analysis in source.analyses:
                        fields.extend(f.name for f in analysis.formulas)
                    selected_analysis = next(
                        (a for a in source.analyses if a.id == element.analysis_id),
                        None,
                    )
                    if selected_analysis is None and source.analyses:
                        selected_analysis = source.analyses[0]
                    if element.kind == "chart" and selected_analysis:
                        from dbvisual.app.analysis.charts import field_name

                        ui.label(
                            "X: "
                            + field_name(selected_analysis.chart.x, selected_analysis)
                        ).classes("text-xs")
                        for series in selected_analysis.chart.series:
                            field = field_name(series.y, selected_analysis)
                            ui.label(
                                tr("editor_query.field_c326a4")
                                + f": {field} · "
                                + tr("form_layout.aggregation_b9ba03")
                                + f": {series.aggregate}({field})"
                            ).classes("text-xs")
                        for formula in selected_analysis.formulas:
                            ui.label(f"{formula.name} = {formula.expression}").classes(
                                "text-xs font-mono"
                            )
                    if element.kind == "summary":
                        ui.select(
                            list(dict.fromkeys([*fields, element.field]))
                            if element.field
                            else list(dict.fromkeys(fields)),
                            value=element.field or None,
                            label=tr("editor_query.field_c326a4"),
                            with_input=True,
                            new_value_mode="add",
                            on_change=lambda event: self.update(
                                "field", event.value or ""
                            ),
                        ).classes("w-full")
                        ui.select(
                            {
                                "sum": tr("form_layout.sum_fc9ce1"),
                                "avg": tr("form_layout.average_15f86c"),
                                "count": tr("form_layout.count_66e129"),
                                "min": tr("form_layout.minimum_5d398e"),
                                "max": tr("form_layout.maximum_a8df2f"),
                            },
                            value=element.aggregation,
                            label=tr("form_layout.aggregation_b9ba03"),
                            on_change=lambda event: self.update(
                                "aggregation", event.value
                            ),
                        ).classes("w-full")
                except ValueError as exc:
                    ui.label(str(exc)).classes("text-negative")
                ui.label(
                    tr("form_layout.rows_all_rows_from_this_source_after_5843c2")
                ).classes("text-xs")
            if element.kind == "filter":
                available = [c.alias or c.name for c in self.draft.spec.columns]
                for block in self.draft.layout:
                    if block.kind in {"summary", "table", "chart"}:
                        try:
                            _, source = source_definition(self.draft, block, self.state)
                            if source.spec:
                                available.extend(
                                    c.alias or c.name for c in source.spec.columns
                                )
                        except ValueError:
                            pass
                ui.select(
                    list(dict.fromkeys([*available, element.field])),
                    label=tr("editor_query.field_c326a4"),
                    value=element.field,
                    with_input=True,
                    new_value_mode="add",
                    on_change=lambda event: self.update("field", event.value or ""),
                ).classes("w-full")
                ui.input(
                    tr("help.808d7dca8a74"),
                    value=element.default or "",
                    on_change=lambda event: self.update("default", event.value),
                ).classes("w-full")
                ui.select(
                    {
                        "eq": tr("form_layout.equals_09b6a6"),
                        "ge": tr("form_layout.on_or_after_3f8455"),
                        "le": tr("form_layout.on_or_before_0973e9"),
                        "contains": tr("form_layout.contains_33e15d"),
                    },
                    value=element.filter_operator,
                    label=tr("editor_query.comparison_2dfcf8"),
                    on_change=lambda event: self.update("filter_operator", event.value),
                )
                ui.select(
                    {
                        "string": tr("form_layout.text_c3328c"),
                        "date": tr("form_layout.date_eb9a4b"),
                        "number": tr("form_layout.number_b7baa1"),
                        "choice": tr("form_layout.choice_0682be"),
                    },
                    value=element.filter_type,
                    label=tr("form_layout.input_type_61bbcb"),
                    on_change=lambda event: self.update("filter_type", event.value),
                )
                targets = {
                    e.id: e.label or e.field or e.kind
                    for e in self.draft.layout
                    if e.kind in {"summary", "table", "chart"}
                }
                ui.select(
                    targets,
                    value=element.targets,
                    multiple=True,
                    label=tr("form_layout.apply_to_blocks_empty_means_all_720ecd"),
                    on_change=lambda event: self.update("targets", event.value or []),
                ).classes("w-full")
                ui.input(
                    tr("form_layout.source_parameter_optional_bb0ef2"),
                    value=element.parameter,
                    on_change=lambda event: self.update("parameter", event.value or ""),
                )
            if element.kind == "field":
                config = next(
                    (f for f in self.draft.fields if f.field == element.field), None
                )
                if config:
                    ui.checkbox(
                        tr("form_layout.read_only_9b19a5"),
                        value=config.read_only,
                        on_change=lambda event: setattr(
                            config, "read_only", event.value
                        ),
                    )
            ui.button(
                tr("designer.remove"), color="negative", on_click=self.remove
            ).props("flat")

    def remove(self):
        id = self.selected
        self.draft.layout = [e for e in self.draft.layout if e.id != id]
        for element in self.draft.layout:
            element.targets = [target for target in element.targets if target != id]
        self.selected = self.draft.layout[0].id if self.draft.layout else None
        self.render()

    async def preview(self):
        from dbvisual.app.components.form_canvas import ResultForm, render_fields
        from dbvisual.app.editor_query import fetch_page
        from dbvisual.app.form_service import resolve_available_values
        from dbvisual.app.rls import open_identity
        from dbvisual.app.sheet_service import (
            build_view,
            column_types,
            resolve_saved_engine,
        )

        try:
            model = synchronize_fields(self.draft)
            connection = self.state.store.get_connection(model.connection_id)
            _, session_settings = open_identity(connection, model.rls)
            engine, metadata = resolve_saved_engine(
                connection, self.state.secrets, session_settings=session_settings
            )
            view = build_view(model.spec, metadata)
            page = (
                await editor_io(fetch_page, engine, metadata, model.spec, {}, 0, 1)
                if any(e.kind == "field" for e in model.layout)
                else None
            )
            record = page.rows[0] if page and page.rows else {}

            def choices():
                return {
                    fc.field: resolve_available_values(
                        engine,
                        metadata,
                        fc.available,
                        main_table=model.spec.main_table,
                        column=view.field_to_column.get(fc.field, fc.field),
                    )
                    for fc in model.fields
                }

            options = await editor_io(choices) if page else {}
            with (
                ui.dialog().props("maximized") as dialog,
                ui.card().classes("w-full gap-3"),
            ):
                ui.label(tr("designer.preview")).classes("text-xl font-semibold")
                ui.label(tr("designer.readonly_preview")).classes("text-sm")
                _, slots = render_fields(
                    model,
                    record,
                    view,
                    column_types(metadata, view),
                    preview=True,
                    options=lambda config: options.get(config.field, []),
                )
                results = ResultForm(model, self.state, slots=slots, preview=True)
                ui.button(
                    tr("form_layout.close_preview_baa550"), on_click=dialog.close
                ).props("outline")
            dialog.open()
            if results.containers:
                await results.refresh()
        except Exception as exc:
            self.error.set_text(
                tr("form_layout.preview_could_not_be_opened_exc_3e73b6", exc=exc)
            )

    def save(self):
        from dbvisual.app.definitions import validated_json

        try:
            model = synchronize_fields(self.draft)
            payload = validated_json(
                "form", model.model_dump(mode="json"), self.state.store
            )
            if not self.state.store.replace_definition_spec(
                self.definition["id"], self.definition["queryspec_json"], payload
            ):
                self.error.set_text(
                    tr(
                        "editor_query.the_definition_changed_reopen_it_before_saving_3ea187"
                    )
                )
                return
        except (ValueError, KeyError) as exc:
            self.error.set_text(str(exc))
            return
        self.dialog.close()
        ui.navigate.reload()


def edit_layout(definition, model):
    designer = FormDesigner(definition, model)
    designer.dialog.open()
    return designer
