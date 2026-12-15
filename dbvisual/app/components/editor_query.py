"""Query filters, parameter prompts and page navigation shared by forms and sheets."""

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr


from nicegui import ui

from dbvisual.app.components.common import confirm_discard
from dbvisual.app.components.editor_busy import editor_io
from dbvisual.app.editor_query import QueryPage, fetch_page
from dbvisual.app.report_service import resolve_param_options
from dbvisual.app.state import get_state
from dbvisual.core.introspect import resolve_table
from dbvisual.core.queryspec import Column, Filter, Param


class EditorPager:
    """Filter prompts, page navigation and query settings of a sheet or form.

    ``dirty()`` tells whether the editor holds unsaved edits; while it does,
    every action that would replace the loaded rows first asks to discard them. ``show(rows)``
    displays a freshly loaded page. ``blocked()`` (optional) returns ``True``,
    after telling the user why, when the editor must not query at all.

    Pages hold at most 500 rows and are ordered by the complete primary key, so
    paging is stable. A table without a primary key shows one bounded preview.
    """

    def __init__(
        self, engine, metadata, definition, model, dirty, show, *, blocked=None
    ):
        self.engine, self.metadata, self.spec = engine, metadata, model.spec
        self.dirty, self.show = dirty, show
        self.blocked = blocked or (lambda: False)
        self.values = {p.name: p.default for p in self.spec.params}
        self.page = QueryPage([])
        self.size = 50
        self.ready = False
        self.busy = False
        self.inputs = {}
        # Created first because loading dropdown choices can already report an
        # error; moved below the controls once they exist.
        self.status = ui.label("").props('role="status"').classes("text-sm")
        with ui.row().classes("items-end gap-2 flex-wrap"):
            for prompt in sorted(self.spec.params, key=lambda p: p.order):
                label = (prompt.label or prompt.name) + (
                    " *" if prompt.required else ""
                )
                if prompt.available.source != "none":
                    widget = ui.select({}, label=label, multiple=prompt.multi)
                else:
                    default = self.values[prompt.name]
                    text = (
                        join_text(", ", map(str, default))
                        if isinstance(default, list)
                        else default
                    )
                    widget = ui.input(label, value=None if text is None else str(text))
                self.inputs[prompt.name] = widget
            for prompt in self.spec.params:
                if prompt.available.source != "none":
                    self.options(prompt)
                    if prompt.default is not None:
                        self.inputs[prompt.name].value = prompt.default
                    if prompt.depends_on in self.inputs:
                        self.inputs[prompt.depends_on].on_value_change(
                            lambda _, p=prompt: self.options(p)
                        )
            ui.button(
                tr("editor_query.apply_filters_926161"),
                on_click=lambda: self.load(0, apply=True),
            )
            # (handlers return the coroutine of ``load``; NiceGUI awaits it)
            ui.button(
                tr("editor_query.discard_edits_2486eb"), on_click=self.discard
            ).props("flat")
            self.previous = (
                ui.button(
                    icon="chevron_left",
                    on_click=lambda: self.load(self.page.index - 1),
                )
                .props('aria-label="Previous page"')
                .tooltip(tr("editor_query.previous_page_81f547"))
            )
            self.next = (
                ui.button(
                    icon="chevron_right",
                    on_click=lambda: self.load(self.page.index + 1),
                )
                .props('aria-label="Next page"')
                .tooltip(tr("editor_query.next_page_4bfc19"))
            )
            self.limit = ui.select(
                [25, 50, 100, 250],
                value=self.size,
                label=tr("editor_query.rows_per_page_af2f9c"),
            ).classes("w-40")
            ui.button(
                icon="tune",
                on_click=lambda: self.configure(definition, model),
            ).props('flat dense aria-label="Query settings"').tooltip(
                tr("editor_query.query_settings_753199")
            ).set_visibility(not definition.get("temporary"))
        self.status.move()
        self.previous.disable()
        self.next.disable()

    async def discard(self):
        """Reload the page from the database after the user agrees to drop edits."""
        if self.ready and self.dirty() and await confirm_discard():
            await self.refresh()

    def options(self, prompt):
        """(Re)load the choices of a dropdown prompt, e.g. after its parent changed."""
        values = {name: w.value for name, w in self.inputs.items()}
        widget = self.inputs[prompt.name]
        try:
            opts = resolve_param_options(
                self.engine,
                self.metadata,
                prompt,
                main_table=self.spec.main_table,
                parent_values=values,
            )
        except Exception as exc:
            # Same place as page-load errors, so a broken lookup query is visible.
            opts = []
            self.status.set_text(
                tr(
                    "editor_query.choices_for_prompt_label_or_prompt_name_0e0397",
                    prompt_label_or_prompt_name=prompt.label or prompt.name,
                    exc=exc,
                )
            )
        widget.set_options(
            {o["value"]: o["label"] for o in opts}, value=[] if prompt.multi else None
        )

    async def allow_navigation(self) -> bool:
        """True when nothing is unsaved, or the user agreed to discard it."""
        return not self.dirty() or await confirm_discard()

    async def load(self, index=0, *, apply=False):
        """Fetch page ``index`` after the unsaved-edits question, if any.

        ``apply`` takes the filters and the page size from the inputs.
        """
        if await self.allow_navigation():
            await self._load(index, apply=apply)

    async def _load(self, index=0, *, apply=False):
        """Fetch and show page ``index`` without asking (first load, reloads)."""
        if self.busy or self.blocked():
            return
        values = {n: w.value for n, w in self.inputs.items()} if apply else self.values
        size = self.limit.value if apply else self.size
        self.busy = True
        try:
            page = await editor_io(
                fetch_page, self.engine, self.metadata, self.spec, values, index, size
            )
            if page is None:
                return
            if not page.rows and index:
                page = await editor_io(
                    fetch_page, self.engine, self.metadata, self.spec, values, 0, size
                )
                if page is None:
                    return
        except Exception as exc:
            self.status.set_text(str(exc))
            return
        finally:
            self.busy = False
        self.page, self.values, self.size, self.ready = page, values, size, True
        self.previous.set_enabled(page.index > 0)
        self.next.set_enabled(page.has_next)
        scope = tr("pager.scope")
        if not list(resolve_table(self.metadata, self.spec.main_table).primary_key):
            scope = tr("pager.keyless")
        self.status.set_text(
            tr(
                "editor_query.page_page_index_1_len_page_rows_b75d04",
                page_index_1=page.index + 1,
                len_page_rows=len(page.rows),
                scope=scope,
            )
        )
        self.show(page.rows)

    async def refresh(self):
        """Reload the current page, dropping whatever the editor holds."""
        await self._load(self.page.index)

    async def configure(self, definition, model):
        """Edit the definition's filters; saving reloads the page."""
        if not await self.allow_navigation():
            return
        with ui.dialog() as dlg, ui.card().classes("w-[750px] max-w-full"):
            ui.label(tr("editor_query.query_settings_753199")).classes(
                "text-xl font-bold"
            )
            draft = model.model_copy(deep=True)
            listing = ui.column().classes("w-full")

            def render():
                listing.clear()
                with listing:
                    for flt in draft.spec.filters:
                        with ui.row():
                            ui.label(
                                f"{flt.column.table}.{flt.column.name} {flt.op} · {flt.param}"
                            )
                            ui.button(
                                icon="delete", on_click=lambda f=flt: remove(f)
                            ).props('flat dense aria-label="Remove filter"').tooltip(
                                tr("editor_query.remove_filter_97f6a4")
                            )

            def remove(flt):
                draft.spec.filters.remove(flt)
                if not any(f.param == flt.param for f in draft.spec.filters):
                    draft.spec.params = [
                        p for p in draft.spec.params if p.name != flt.param
                    ]
                render()

            render()
            cols = {c.alias or c.name: c for c in draft.spec.columns}
            column = ui.select(list(cols), label=tr("editor_query.field_c326a4"))
            with ui.row():
                op = ui.select(
                    {
                        "eq": tr("editor_query.eq_a9c619"),
                        "ne": tr("editor_query.ne_f60d2a"),
                        "lt": tr("editor_query.lt_5f3acf"),
                        "le": tr("editor_query.le_593b74"),
                        "gt": tr("editor_query.gt_7ddf98"),
                        "ge": tr("editor_query.ge_a9060b"),
                        "like": tr("editor_query.like_c4eb7d"),
                        "in": tr("editor_query.in_af10ef"),
                    },
                    value="eq",
                    label=tr("editor_query.comparison_2dfcf8"),
                )
                kind = ui.select(
                    {
                        "string": tr("editor_query.string_ecb252"),
                        "integer": tr("editor_query.integer_1178ca"),
                        "float": tr("editor_query.float_685e80"),
                        "boolean": tr("editor_query.boolean_486474"),
                        "date": tr("editor_query.date_e927d0"),
                        "datetime": tr("editor_query.datetime_89ffad"),
                    },
                    value="string",
                    label=tr("editor_query.value_type_a95648"),
                )
                caption = ui.input(tr("editor_query.prompt_label_bd4b2f"))
                required = ui.checkbox(tr("editor_query.required_eed6bf"), value=True)

            def add():
                if not column.value:
                    ui.notify(tr("editor_query.choose_a_field_43cc19"))
                    return
                col = cols[column.value]
                name = col.name
                n = 1
                while any(p.name == name for p in draft.spec.params):
                    n += 1
                    name = f"{col.name}_{n}"
                draft.spec.params.append(
                    Param(
                        name=name,
                        type=kind.value,
                        multi=op.value == "in",
                        label=caption.value or name,
                        required=required.value,
                    )
                )
                draft.spec.filters.append(
                    Filter(
                        column=Column(table=col.table, name=col.name),
                        op=op.value,
                        param=name,
                    )
                )
                render()

            ui.button(tr("editor_query.add_filter_85425f"), on_click=add)

            def save():
                ok = get_state().store.replace_definition_spec(
                    definition["id"], definition["queryspec_json"], draft.to_json()
                )
                if not ok:
                    ui.notify(
                        tr(
                            "editor_query.the_definition_changed_reopen_it_before_saving_3ea187"
                        ),
                        type="warning",
                    )
                    return
                dlg.close()
                ui.navigate.reload()

            with ui.row():
                ui.button(tr("editor_query.save_query_settings_1d17bf"), on_click=save)
                ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
        dlg.open()
