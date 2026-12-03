"""Notebook pages: the list of notebooks and the notebook editor (LA-13).

``/notebooks`` lists the notebooks of the data folder: new, import, open,
rename, export and delete. ``/notebooks/<name>`` edits one notebook: ordered
Python and Markdown cells, run / run all / interrupt / restart, the outputs
under each cell, the review of proposed writes.

Opening either page runs nothing. The kernel starts with the first **Run** and
ends when the page closes.

What is shown is inert. Text is shown as text, an image as an image, a table
as a table, Markdown is sanitised by the browser component, and the chart of a
published result is drawn by DBVisual from its rows. Nothing from a notebook
file is inserted as HTML or as chart options.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

import re
from typing import Any

from nicegui import ui

from dbvisual.app.analysis.session import get_session
from dbvisual.app.components.common import confirm, icon_button
from dbvisual.app.identity import get_identity
from dbvisual.app.notebook_runtime import (
    NotebookRuntime,
    new_cell,
    open_runtime,
    published_plot,
)
from dbvisual.app.notebook_store import (
    EXTENSION,
    create_notebook,
    delete_notebook,
    import_notebook,
    list_notebooks,
    load_notebook,
    notebook_url,
    notebooks_dir,
    rename_notebook,
)
from dbvisual.app.notebook_write import SHOWN_CHANGES, Proposal
from dbvisual.app.shell import editor_title, frame, guard_unsaved
from dbvisual.app.state import get_state
from dbvisual.notebook.document import (
    MAX_TABLE_ROWS,
    PUBLISHED_MIME,
    TABLE_MIME,
    Cell,
    NotebookError,
    to_ipynb,
)
from dbvisual.notebook.kernel import display_text
from dbvisual.notebook.wire import decode_rows

# Colour codes Jupyter puts into tracebacks; shown as text they are noise.
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_BASE64 = re.compile(r"^[A-Za-z0-9+/=\s]+$")
_MONO = "font-mono text-sm whitespace-pre-wrap break-words w-full"

_STATES = {
    "stopped": tr("notebook.kernel_stopped"),
    "starting": tr("notebook.kernel_starting"),
    "idle": tr("notebook.kernel_idle"),
    "busy": tr("notebook.kernel_busy"),
    "dead": tr("notebook.kernel_dead"),
}


# -- list ----------------------------------------------------------------------


@ui.page("/notebooks")
def notebooks_page() -> None:
    """List the notebooks, with new, import, open, rename, export and delete."""
    with frame(active="/notebooks"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(tr("notebooks.notebooks_251ce0")).classes("text-2xl font-bold")
            with ui.row().classes("gap-2"):
                ui.button(
                    tr("notebooks.new_notebook_7d099d"),
                    icon="add",
                    on_click=lambda: new(),
                ).props("color=primary")
                ui.button(
                    tr("notebooks.import_notebook_db6514"),
                    icon="upload_file",
                    on_click=lambda: importer.open(),
                ).props("outline")
        ui.label(tr("notebooks.python_notebooks_that_read_the_data_of_f38787")).classes(
            "text-sm text-gray-600"
        )
        listing = ui.column().classes("w-full gap-1")

        def refresh() -> None:
            listing.clear()
            with listing:
                found = list_notebooks()
                if not found:
                    ui.label(tr("notebooks.no_notebooks_yet_df4305")).classes(
                        "text-gray-500"
                    )
                for info in found:
                    with ui.row().classes(
                        "w-full items-center justify-between border-b py-1 no-wrap"
                    ):
                        with ui.column().classes("gap-0 min-w-0"):
                            ui.label(info.name).classes("font-medium truncate")
                            ui.label(
                                tr(
                                    "notebooks.saved_info_modified_y_m_d_h_59aa5e",
                                    info_modified=info.modified,
                                )
                            ).classes("text-xs text-gray-500")
                        with ui.row().classes("gap-1 no-wrap"):
                            ui.button(
                                tr("analysis_host.open_cf9b77"),
                                on_click=lambda n=info.name: ui.navigate.to(
                                    notebook_url(n)
                                ),
                            ).props(f'flat aria-label="Open notebook {info.name}"')
                            icon_button(
                                "edit",
                                tr(
                                    "notebooks.rename_info_name_df4eb7",
                                    info_name=info.name,
                                ),
                                lambda n=info.name: rename(n),
                            )
                            icon_button(
                                "download",
                                tr(
                                    "notebooks.export_info_name_as_ipynb_875f0d",
                                    info_name=info.name,
                                ),
                                lambda n=info.name: export(n),
                            )
                            icon_button(
                                "delete",
                                tr(
                                    "notebooks.delete_info_name_62ac1d",
                                    info_name=info.name,
                                ),
                                lambda n=info.name: remove(n),
                                "flat color=negative",
                            )

        async def ask_name(title: str, value: str = "") -> str | None:
            with ui.dialog() as dialog, ui.card().classes("w-[420px] max-w-full gap-2"):
                ui.label(title).classes("text-lg font-semibold")
                name = (
                    ui.input(tr("notebooks.notebook_name_6b8127"), value=value)
                    .props("autofocus")
                    .classes("w-full")
                )
                name.on("keydown.enter", lambda: dialog.submit(name.value))
                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button(
                        tr("common.cancel"), on_click=lambda: dialog.submit(None)
                    ).props("flat")
                    ui.button(
                        tr("common.save"), on_click=lambda: dialog.submit(name.value)
                    ).props("color=primary")
            answer = await dialog
            dialog.delete()
            return answer

        async def new() -> None:
            name = await ask_name("New notebook")
            if name is None:
                return
            try:
                created = create_notebook(name)
            except NotebookError as exc:
                ui.notify(str(exc), type="warning")
                return
            ui.navigate.to(notebook_url(created))

        async def rename(old: str) -> None:
            name = await ask_name(f"Rename “{old}”", old)
            if name is None or name.strip() == old:
                return
            try:
                rename_notebook(old, name)
            except NotebookError as exc:
                ui.notify(str(exc), type="warning")
                return
            refresh()

        def export(name: str) -> None:
            ui.download(str(notebooks_dir() / f"{name}{EXTENSION}"))

        async def remove(name: str) -> None:
            if await confirm(
                tr("notebooks.delete_notebook_name_f4d39b", name=name),
                tr("notebooks.its_cells_and_saved_outputs_are_removed_c567b7"),
                tr("analysis_host.delete_f6fdbe"),
            ):
                delete_notebook(name)
                refresh()

        with ui.dialog() as importer, ui.card().classes("w-[460px] max-w-full gap-2"):
            ui.label(tr("notebooks.import_notebook_db6514")).classes(
                "text-lg font-semibold"
            )
            ui.label(
                tr("notebooks.choose_a_jupyter_notebook_ipynb_format_4_cabe7a")
            ).classes("text-sm text-gray-600")

            async def uploaded(event: Any) -> None:
                try:
                    name = import_notebook(event.file.name, await event.file.read())
                except NotebookError as exc:
                    ui.notify(str(exc), type="warning", multi_line=True)
                    return
                importer.close()
                ui.notify(
                    tr("notebooks.imported_as_name_no_cell_was_run_928cfd", name=name),
                    type="positive",
                )
                refresh()

            ui.upload(on_upload=uploaded, auto_upload=True).props(
                'accept=".ipynb,application/x-ipynb+json,application/json"'
            ).classes("w-full")
            with ui.row().classes("w-full justify-end"):
                ui.button(
                    tr("analysis_view.close_bbfa77"), on_click=importer.close
                ).props("flat")

        refresh()


# -- outputs ---------------------------------------------------------------------


def _table(fields: list[str], rows: list[list[str]], total: int, units: dict) -> None:
    """A table output: text cells only."""
    columns = [
        {
            "name": f"c{i}",
            "label": f"{name} [{units[name]}]" if units.get(name) else name,
            "field": f"c{i}",
            "align": "left",
        }
        for i, name in enumerate(fields)
    ]
    ui.table(
        columns=columns,
        rows=[{f"c{i}": value for i, value in enumerate(row)} for row in rows],
        pagination=10 if len(rows) > 10 else None,
    ).props("dense flat bordered").classes("w-full")
    shown = "" if total <= len(rows) else f" · the first {len(rows):,} are shown"
    ui.label(
        tr(
            "notebooks.total_row_if_total_1_else_s_b7d82a",
            total=total,
            if_total_1_else_s="" if total == 1 else "s",
            shown=shown,
        )
    ).classes("text-xs text-gray-600")


def render_output(
    output: dict[str, Any], cell_id: str = "", notebook_name: str = ""
) -> None:
    """Draw one stored output. Everything is shown as data; nothing can run."""
    kind = output.get("output_type")
    if kind == "stream":
        tint = " bg-red-50 text-red-900 px-1" if output.get("name") == "stderr" else ""
        ui.label(output.get("text", "")).classes(_MONO + tint)
        return
    if kind == "error":
        lines = [_ANSI.sub("", line) for line in output.get("traceback") or []]
        text = (
            join_text("\n", lines) or f"{output.get('ename')}: {output.get('evalue')}"
        )
        ui.label(text).props('role="alert"').classes(
            _MONO + " bg-red-50 text-red-900 p-2 rounded"
        )
        return
    data = output.get("data") or {}
    if PUBLISHED_MIME in data:
        payload = data[PUBLISHED_MIME]
        ui.label(
            tr("notebooks.published_payload_name_e78189", payload_name=payload["name"])
        ).classes("text-sm font-semibold")
        origin = tr(
            "notebook.origin",
            notebook=notebook_name,
            cell=cell_id,
            name=payload["name"],
        )
        ui.label(origin).classes("text-xs")
        plot = published_plot(payload)
        fields = payload["fields"]
        shown = decode_rows(fields, payload["rows"][:MAX_TABLE_ROWS])
        with ui.row().classes("gap-2"):
            mode = ui.toggle(
                {
                    "Table": tr("notebooks.table_0424f6"),
                    "Chart": tr("designer.chart"),
                    "Compare": tr("notebooks.compare_8d105c"),
                    "Present chart": tr("notebooks.present_chart_9480ef"),
                },
                value="Compare" if plot else "Table",
            )
        table_box = ui.column().classes("w-full")
        with table_box:
            _table(
                fields,
                [[display_text(row[name]) for name in fields] for row in shown],
                payload["total"],
                payload["units"],
            )
        chart_box = ui.column().classes("w-full")
        with chart_box:
            if payload.get("title"):
                ui.label(payload["title"]).classes("text-sm font-semibold")
            if plot is not None and plot.option and not plot.empty_reason:
                from dbvisual.app.components.chart_details import chart_click, show_data

                chart = ui.echart(
                    plot.option,
                    on_point_click=lambda event: chart_click(
                        event, plot, plot.revision, plot.analysis, source=origin
                    ),
                ).classes("w-full h-[240px]")
                for line in plot.context:
                    ui.label(line).classes("text-xs")
                ui.button(
                    tr("analysis_view.show_chart_data_b2ee09"),
                    on_click=lambda: show_data(
                        plot, plot.revision, plot.analysis, source=origin
                    ),
                ).props("outline size=sm")
                ui.label(
                    tr("notebooks.series_settings_edit_this_cell_s_dbv_0285bc")
                ).classes("text-xs")
            elif plot is not None and plot.empty_reason:
                ui.label(plot.empty_reason).classes("text-sm text-amber-700")

        def display_mode():
            table_box.set_visibility(mode.value in ("Table", "Compare"))
            chart_box.set_visibility(mode.value != "Table")
            if plot and plot.option and not plot.empty_reason:
                chart.classes(
                    remove="h-[240px] h-[420px]",
                    add="h-[420px]" if mode.value == "Present chart" else "h-[240px]",
                )
                ui.run_javascript("window.dispatchEvent(new Event('resize'))")

        mode.on_value_change(lambda _: display_mode())
        if not plot:
            mode.set_visibility(False)
            chart_box.set_visibility(False)
        return
    if TABLE_MIME in data:
        table = data[TABLE_MIME]
        _table(table["fields"], table["rows"], table["total"], table["units"])
        return
    if "image/png" in data and _BASE64.match(data["image/png"]):
        source = "data:image/png;base64," + join_text("", data["image/png"].split())
        ui.image(source).props('fit=scale-down alt="Image output"').classes(
            "max-w-full"
        ).style("max-height: 640px")
        return
    if "text/plain" in data:
        ui.label(data["text/plain"]).classes(_MONO)


# -- editor ----------------------------------------------------------------------


class _CellView:
    """One cell on the page: its editor, its controls and its outputs."""

    def __init__(self, page: _NotebookPage, cell: Cell) -> None:
        self.page, self.cell = page, cell
        with (
            ui.card()
            .props("flat bordered")
            .classes("w-full gap-1 p-2")
            .mark("notebook-cell")
        ):
            with ui.row().classes("w-full items-center gap-1 no-wrap"):
                self.count = ui.label("").classes(
                    "font-mono text-sm text-gray-600 w-14 shrink-0"
                )
                ui.select(
                    {
                        "code": tr("notebooks.python_6e3604"),
                        "markdown": tr("notebooks.markdown_23e67f"),
                    },
                    value=cell.kind,
                    on_change=lambda e: page.set_kind(cell, e.value),
                ).props('dense borderless aria-label="Cell type"').classes("w-28")
                self.status = ui.row().classes("items-center gap-1 grow")
                if cell.kind == "code":
                    icon_button(
                        "play_arrow",
                        tr("notebooks.run_cell_shift_enter_a72902"),
                        self.run,
                    )
                    with icon_button(
                        "more_vert", tr("notebooks.cell_options_c799b9"), None
                    ):
                        with ui.menu():
                            ui.checkbox(
                                tr("notebooks.rerun_when_data_changes_bafe59"),
                                value=cell.reactive,
                                on_change=lambda e: self.set_reactive(e.value),
                            ).classes("px-3").tooltip(
                                tr(
                                    "notebooks.runs_again_by_itself_after_the_input_d51baf"
                                )
                            )
                else:
                    self.edit_button = ui.button(
                        tr("notebooks.edit_text_6597b9"),
                        on_click=lambda: self.set_editing(True),
                    ).props("flat dense no-caps")
                icon_button(
                    "arrow_upward",
                    tr("notebooks.move_cell_up_d31dfc"),
                    lambda: page.move(cell, -1),
                )
                icon_button(
                    "arrow_downward",
                    tr("notebooks.move_cell_down_8b3ed7"),
                    lambda: page.move(cell, 1),
                )
                icon_button(
                    "add",
                    tr("notebooks.add_cell_below_1ff982"),
                    lambda: page.add(cell.kind, cell),
                )
                icon_button(
                    "delete",
                    tr("notebooks.delete_cell_1d3a39"),
                    lambda: page.delete(cell),
                    "flat color=negative",
                )
            self.editor = (
                ui.codemirror(
                    cell.source,
                    language="Python" if cell.kind == "code" else "Markdown",
                    line_wrapping=True,
                    on_change=self.changed,
                    keymap={"Shift-Enter": self.run, "Mod-s": page.save},
                )
                .classes("w-full border rounded")
                .style("height: auto; max-height: 420px")
            )
            self.editor.props(
                f'aria-label="{"Python" if cell.kind == "code" else "Markdown"} cell"'
            )
            if cell.kind == "markdown":
                self.preview = ui.markdown(cell.source).classes("w-full")
                self.set_editing(not cell.source.strip())
            else:
                self.outputs = ui.column().classes("w-full gap-1")
        self.refresh()

    def changed(self, event) -> None:
        self.cell.source = event.value or ""
        self.page.runtime.touch()
        if self.cell.kind == "markdown":
            self.preview.set_content(self.cell.source)

    def set_reactive(self, value: bool) -> None:
        self.cell.reactive = bool(value)
        self.page.runtime.touch()
        self.refresh()

    def set_editing(self, editing: bool) -> None:
        """Markdown: show the editor, or only the rendered text."""
        self.editor.set_visibility(editing)
        self.edit_button.set_visibility(not editing)
        self.preview.set_visibility(not editing or bool(self.cell.source.strip()))

    async def run(self) -> None:
        if self.cell.kind == "markdown":
            self.set_editing(False)  # Shift+Enter on text: show it rendered
            return
        await self.page.runtime.run_cells([self.cell.id])

    def refresh(self) -> None:
        cell, runtime = self.cell, self.page.runtime
        if cell.kind != "code":
            self.count.set_text("")
            return
        running = runtime.running_cell == cell.id
        self.count.set_text("[*]" if running else f"[{cell.execution_count or ' '}]")
        self.status.clear()
        with self.status:
            if running:
                ui.spinner(size="xs")
                ui.label(tr("notebooks.running_73989d")).classes(
                    "text-xs text-gray-600"
                )
            elif runtime.is_queued(cell.id):
                ui.badge(tr("notebooks.33d30632848d"), color="grey")
            elif runtime.is_stale(cell.id):
                ui.badge(tr("help.189cc40c2206"), color="orange").tooltip(
                    tr("notebooks.the_input_changed_after_this_cell_ran_4fffd3")
                )
            if cell.reactive:
                ui.badge(tr("notebooks.2ca03e4b0e9e"), color="blue").props("outline")
        self.outputs.clear()
        with self.outputs:
            for output in cell.outputs:
                render_output(output, cell.id, self.page.runtime.name)


class _NotebookPage:
    """The editor of one notebook."""

    def __init__(self, runtime: NotebookRuntime) -> None:
        self.runtime = runtime
        self.views: dict[str, _CellView] = {}
        self._pending: set[str] = set()
        self._all_pending = False
        notebook = runtime.notebook

        with ui.row().classes("w-full items-center justify-between flex-wrap gap-2"):
            editor_title(runtime.name, "/notebooks", tr("notebooks.notebooks_251ce0"))
            self.kernel = ui.label("").props('role="status"').classes("text-sm")
        self.input = ui.label("").classes("text-sm text-gray-600")
        with ui.row().classes("w-full items-center gap-2 flex-wrap"):
            ui.button(
                tr("notebooks.run_all_6b9099"),
                icon="playlist_play",
                on_click=self.run_all,
            ).props("color=primary")
            self.stop = ui.button(
                tr("notebooks.interrupt_d5db45"),
                icon="stop",
                on_click=runtime.interrupt,
            ).props("outline color=negative")
            ui.button(
                tr("notebooks.restart_kernel_816b00"),
                icon="restart_alt",
                on_click=self.restart,
            ).props("outline")
            ui.button(
                tr("notebooks.clear_outputs_54823e"),
                icon="layers_clear",
                on_click=runtime.clear_outputs,
            ).props("flat")
            self.save_button = ui.button(
                tr("common.save"), icon="save", on_click=self.save
            ).props("outline")
            ui.button(
                tr("notebooks.export_ipynb_cef584"),
                icon="download",
                on_click=self.export,
            ).props("flat")
        self.problem = (
            ui.label("").props('role="alert"').classes("text-sm text-red-700")
        )
        self.reviews = ui.column().classes("w-full gap-2")
        self.cells = ui.column().classes("w-full gap-2")
        with ui.row().classes("gap-2"):
            ui.button(
                tr("notebooks.python_cell_a47423"),
                icon="add",
                on_click=lambda: self.add("code"),
            ).props("outline size=sm")
            ui.button(
                tr("notebooks.markdown_cell_ed27b3"),
                icon="add",
                on_click=lambda: self.add("markdown"),
            ).props("outline size=sm")
        if not notebook.cells:
            notebook.cells.append(new_cell())
        self.render_cells()
        self.render_reviews()
        self.update_state()
        runtime.listeners.append(self.on_runtime)
        # Many outputs may arrive in a burst: draw them a few times a second.
        ui.timer(0.2, self.flush)

    # -- runtime events ------------------------------------------------------------

    def on_runtime(self, what: str, cell_id: str | None) -> None:
        if what == "cell" and cell_id:
            self._pending.add(cell_id)
        else:
            self._all_pending = True

    def flush(self) -> None:
        if self._all_pending:
            self._all_pending = False
            self.update_state()
            self.render_reviews()
            self._pending.update(self.views)
        pending, self._pending = self._pending, set()
        for cell_id in pending:
            view = self.views.get(cell_id)
            if view is not None:
                view.refresh()

    def update_state(self) -> None:
        runtime = self.runtime
        self.kernel.set_text(_STATES.get(runtime.state, runtime.state))
        self.kernel.classes(
            replace="text-sm "
            + {"busy": "text-amber-700", "dead": "text-red-700"}.get(
                runtime.state, "text-gray-700"
            )
        )
        self.problem.set_text(runtime.problem)
        self.input.set_text(
            tr(
                "notebooks.input_dbv_read_runtime_input_text_f78a16",
                runtime_input_text=runtime.input_text,
            )
        )
        self.stop.set_enabled(runtime.state == "busy")

    # -- cells ---------------------------------------------------------------------

    def render_cells(self) -> None:
        self.cells.clear()
        self.views.clear()
        with self.cells:
            for cell in self.runtime.notebook.cells:
                self.views[cell.id] = _CellView(self, cell)

    def add(self, kind: str, after: Cell | None = None) -> None:
        cells = self.runtime.notebook.cells
        index = cells.index(after) + 1 if after in cells else len(cells)
        cells.insert(index, new_cell(kind))
        self.runtime.touch()
        self.render_cells()

    def move(self, cell: Cell, step: int) -> None:
        cells = self.runtime.notebook.cells
        index = cells.index(cell)
        target = index + step
        if 0 <= target < len(cells):
            cells[index], cells[target] = cells[target], cells[index]
            self.runtime.touch()
            self.render_cells()

    async def delete(self, cell: Cell) -> None:
        if cell.source.strip() and not await confirm(
            tr("notebooks.delete_this_cell_5b6d1c"),
            tr("notebooks.its_text_and_its_outputs_are_removed_4fd36e"),
            tr("analysis_host.delete_f6fdbe"),
        ):
            return
        if self.runtime.running_cell == cell.id:
            self.runtime.interrupt()
        self.runtime.notebook.cells.remove(cell)
        self.runtime.touch()
        self.render_cells()

    def set_kind(self, cell: Cell, kind: str) -> None:
        if kind == cell.kind:
            return
        cell.kind = "markdown" if kind == "markdown" else "code"
        cell.outputs, cell.execution_count, cell.reactive = [], None, False
        self.runtime.touch()
        self.render_cells()

    # -- toolbar -------------------------------------------------------------------

    async def run_all(self) -> None:
        await self.runtime.run_cells([c.id for c in self.runtime.notebook.cells])

    async def restart(self) -> None:
        if self.runtime.state in ("idle", "busy") and not await confirm(
            tr("notebooks.restart_the_kernel_35bd6c"),
            tr("notebooks.the_running_cell_is_stopped_and_all_c4579b"),
            tr("notebooks.restart_kernel_816b00"),
        ):
            return
        await self.runtime.restart()
        if self.runtime.state == "idle":
            ui.notify(
                tr("notebooks.kernel_restarted_its_variables_are_cleared_617ffa"),
                type="positive",
            )

    def save(self) -> None:
        try:
            self.runtime.save()
        except OSError as exc:
            ui.notify(
                tr("notebooks.the_notebook_could_not_be_saved_exc_e4333c", exc=exc),
                type="negative",
            )
            return
        ui.notify(tr("notebooks.notebook_saved_6e4bbf"), type="positive")

    def export(self) -> None:
        ui.download(
            to_ipynb(self.runtime.notebook).encode("utf-8"),
            f"{self.runtime.name}{EXTENSION}",
        )

    # -- review of proposed writes ---------------------------------------------------

    def render_reviews(self) -> None:
        self.reviews.clear()
        with self.reviews:
            for proposal in self.runtime.proposals:
                self._review(proposal)

    def _review(self, proposal: Proposal) -> None:
        with (
            ui.card()
            .classes("w-full gap-2 border-2 border-amber-400")
            .mark("review-write")
        ):
            ui.label(
                tr(
                    "notebooks.review_write_to_proposal_table_ccff72",
                    proposal_table=proposal.table,
                )
            ).classes("text-lg font-semibold")
            ui.label(
                tr(
                    "notebooks.proposal_summary_rows_are_matched_by_join_ba2e49",
                    proposal_summary=proposal.summary,
                    join_proposal_key=join_text(", ", proposal.key),
                )
            ).classes("text-sm")
            lines = []
            for change in proposal.changes[:SHOWN_CHANGES]:
                key = join_text(
                    ", ", (f"{k}={display_text(v)}" for k, v in change.key.items())
                )
                for name, value in change.values.items():
                    if change.kind == "insert" and name in change.key:
                        continue
                    lines.append(
                        {
                            "kind": "Add" if change.kind == "insert" else "Change",
                            "key": key,
                            "field": name,
                            "old": display_text(change.before.get(name))
                            if change.kind == "update"
                            else "",
                            "new": display_text(value),
                        }
                    )
            ui.table(
                columns=[
                    {"name": n, "label": label, "field": n, "align": "left"}
                    for n, label in (
                        ("kind", "Action"),
                        ("key", "Row"),
                        ("field", "Column"),
                        ("old", "Stored value"),
                        ("new", "New value"),
                    )
                ],
                rows=lines,
                pagination=10 if len(lines) > 10 else None,
            ).props("dense flat bordered").classes("w-full")
            if len(proposal.changes) > SHOWN_CHANGES:
                ui.label(
                    tr(
                        "notebooks.the_first_shown_changes_of_len_proposal_3495dc",
                        SHOWN_CHANGES=SHOWN_CHANGES,
                        len_proposal_changes=len(proposal.changes),
                    )
                ).classes("text-xs text-gray-600")
            with ui.row().classes("gap-2"):
                ui.button(
                    tr("notebooks.write_to_database_b9c8aa"),
                    icon="save",
                    on_click=lambda p=proposal: self.write(p),
                ).props("color=primary")
                ui.button(
                    tr("notebooks.discard_36fff6"),
                    on_click=lambda p=proposal: self.runtime.discard(p.id),
                ).props("flat")

    async def write(self, proposal: Proposal) -> None:
        problem = await self.runtime.write(proposal.id)
        if problem:
            ui.notify(
                problem, type="negative", multi_line=True, timeout=0, close_button=True
            )
        else:
            ui.notify(
                tr(
                    "notebooks.written_to_proposal_table_proposal_inserts_added_484abb",
                    proposal_table=proposal.table,
                    proposal_inserts=proposal.inserts,
                    proposal_updates=proposal.updates,
                ),
                type="positive",
            )


@ui.page("/notebooks/{name}")
def notebook_editor(name: str, session: str = "") -> None:
    """Edit and run one notebook. Opening it runs no cell."""
    with frame(active="/notebooks"):
        try:
            notebook = load_notebook(name)
        except NotebookError as exc:
            ui.label(str(exc)).classes("text-red-600")
            ui.button(
                tr("notebooks.back_b52b36"),
                on_click=lambda: ui.navigate.to("/notebooks"),
            ).props("flat")
            return
        live = get_session(session) if session else None
        if live is not None and live.identity != get_identity():
            live = None  # opened under another identity: use the saved input
        runtime = open_runtime(get_state(), name, notebook, live)
        ui.context.client.on_delete(runtime.close)
        guard_unsaved(lambda: runtime.dirty)
        _NotebookPage(runtime)
