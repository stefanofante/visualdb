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

import json
import re
import time
from typing import Any

from nicegui import ui

from dbvisual.app.analysis.session import get_session
from dbvisual.app.components.common import confirm, icon_button
from dbvisual.app.identity import get_identity
from dbvisual.app.notebook_runtime import (
    NotebookRuntime,
    open_runtime,
    published_plot,
)
from dbvisual.app.notebook_store import (
    EXTENSION,
    create_notebook,
    delete_notebook,
    discard_draft,
    import_notebook,
    list_notebooks,
    load_notebook,
    notebook_url,
    notebooks_dir,
    recover_draft,
    rename_notebook,
    save_draft,
)
from dbvisual.app.notebook_write import SHOWN_CHANGES, Proposal
from dbvisual.app.shell import editor_title, frame, guard_unsaved, navigate
from dbvisual.app.state import get_state
from dbvisual.i18n import join_text
from dbvisual.i18n import t as tr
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
def notebooks_page(new: bool = False) -> None:
    """List the notebooks, with new, import, open, rename, export and delete."""
    with frame(active="/notebooks"):
        with ui.row().classes("w-full items-center justify-between"):
            ui.label(tr("notebooks.notebooks_251ce0")).classes("text-2xl font-bold")
            with ui.row().classes("gap-2"):
                ui.button(
                    tr("notebooks.new_notebook_7d099d"),
                    icon="add",
                    on_click=lambda: create(),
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
                                on_click=lambda n=info.name: navigate(notebook_url(n)),
                            ).props(
                                f'flat aria-label="Open notebook {info.name}"'
                            ).mark("open-notebook")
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

        async def create() -> None:
            name = await ask_name(tr("notebooks.new_notebook_7d099d"))
            if name is None:
                return
            try:
                created = create_notebook(name)
            except NotebookError as exc:
                ui.notify(str(exc), type="warning")
                return
            navigate(notebook_url(created))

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
        if new:
            ui.timer(0, create, once=True)


# -- outputs ---------------------------------------------------------------------


def _table(fields, rows, total, units, *, typed=False):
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

    def page(first):
        batch = rows[first : first + MAX_TABLE_ROWS]
        if typed:
            batch = [
                [display_text(r[f]) for f in fields] for r in decode_rows(fields, batch)
            ]
        return [{f"c{i}": value for i, value in enumerate(row)} for row in batch]

    table = (
        ui.table(
            columns=columns, rows=page(0), pagination=10 if len(rows) > 10 else None
        )
        .props("dense flat bordered")
        .classes("w-full")
    )
    if len(rows) > MAX_TABLE_ROWS:

        def update(event):
            start = (int(event.value) - 1) * MAX_TABLE_ROWS
            table.rows = page(start)
            table.pagination = {"page": 1, "rowsPerPage": 10}
            label.set_text(
                nb(
                    "rows",
                    first=start + 1,
                    last=min(len(rows), start + MAX_TABLE_ROWS),
                    total=total,
                )
            )

        with ui.row().classes("items-center"):
            ui.pagination(
                1,
                (len(rows) + MAX_TABLE_ROWS - 1) // MAX_TABLE_ROWS,
                value=1,
                on_change=update,
            ).props("max-pages=5 boundary-numbers direction-links dense size=sm")
            label = ui.label(
                nb("rows", first=1, last=MAX_TABLE_ROWS, total=total)
            ).classes("text-xs")
    elif rows:
        ui.label(nb("rows", first=1, last=len(rows), total=total)).classes(
            "text-xs text-gray-600"
        )
    else:
        ui.label("0").classes("text-xs")
    if total > len(rows):
        ui.label(nb("preview")).classes("text-xs text-amber-700")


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
        if output.get("line"):
            ui.label(nb("line", n=output["line"])).classes(
                "text-negative font-semibold"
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
                payload["rows"],
                payload["total"],
                payload["units"],
                typed=True,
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
                ).classes("w-full h-[240px] nb-chart")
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


def nb(key, **values):
    return tr("workspace.nb_" + key, **values)


def _small(icon, label, action):
    button = ui.button(icon=icon, on_click=action).props("dense flat round size=sm")
    button._props.update({"aria-label": label, "title": label})
    return button


class _CellView:
    """Keep the editor mounted while the cell moves or its output changes."""

    def __init__(self, page, cell):
        self.page, self.cell = page, cell
        self.last_output = None
        self.folded = False
        self.card = (
            ui.card()
            .props("flat bordered")
            .classes("w-full gap-1 p-2 nb-cell")
            .mark("notebook-cell")
        )
        with self.card:
            with ui.row().classes("nb-cell-head w-full items-center gap-1 no-wrap"):
                self.position = ui.label().classes("text-xs text-gray-500")
                self.count = ui.label().classes(
                    "font-mono text-sm text-gray-600 shrink-0"
                )
                if cell.kind == "code":
                    _small(
                        "play_arrow",
                        tr("notebooks.run_cell_shift_enter_a72902"),
                        self.run,
                    )
                else:
                    self.edit_button = ui.button(
                        tr("notebooks.edit_text_6597b9"),
                        on_click=lambda: self.set_editing(True),
                    ).props("flat dense no-caps")
                self.status = ui.label().classes("nb-status text-xs grow min-w-0")
                if cell.kind == "code":
                    self.required = ui.button(
                        icon="arrow_upward", on_click=self.go_to_dependency
                    ).props("dense flat no-caps size=sm").classes("nb-required")
                    self.required.set_visibility(False)
                if cell.kind == "code":
                    self.fold = _small("unfold_less", nb("fold"), self.toggle)
                _small(
                    "add",
                    tr("notebooks.add_cell_below_1ff982"),
                    lambda: page.insert(cell, Cell(kind=cell.kind)),
                )
                _small(
                    "more_vert",
                    tr("notebooks.cell_options_c799b9"),
                    lambda: page.options(cell),
                )
            self.editor = (
                ui.codemirror(
                    cell.source,
                    language="Python" if cell.kind == "code" else "Markdown",
                    theme="githubLight",
                    line_wrapping=True,
                    on_change=self.changed,
                    keymap={
                        "Shift-Enter": self.advance,
                        # Mod means Command on macOS. Ctrl must work there as well.
                        "Ctrl-Enter": self.run,
                        "Mod-Enter": self.run,
                        "Alt-Enter": self.run_insert,
                        "Mod-s": page.save,
                    },
                )
                .classes("w-full border rounded")
                .style("height:auto;max-height:420px")
            )
            self.editor.props["data-dbv-editor"] = str(self.editor.id)
            self.editor.props["aria-label"] = tr(
                "notebooks.python_cell_a47423" if cell.kind == "code"
                else "notebooks.markdown_cell_ed27b3"
            )
            self.editor.on("focusin", lambda: page.activate(cell), args=[])
            self.editor.on(
                "keydown.capture",
                self.assist,
                js_handler="""event => {
                if (event.ctrlKey && event.code === 'Space') {
                    event.stopImmediatePropagation()
                    event.preventDefault()
                    emit({})
                }
            }""",
            )
            if cell.kind == "markdown":
                self.preview = ui.markdown(cell.source).classes("w-full")
                self.set_editing(not cell.source.strip())
            else:
                self.outputs = ui.column().classes("w-full gap-1")

    def changed(self, event):
        if event.value == self.cell.source:
            return
        self.cell.source = event.value or ""
        self.page.edited()
        if self.cell.kind == "markdown":
            self.preview.set_content(self.cell.source)

    def toggle(self):
        self.folded = not self.folded
        self.outputs.set_visibility(not self.folded)
        self.fold.props("icon=" + ("unfold_more" if self.folded else "unfold_less"))
        if not self.folded:
            ui.run_javascript("window.dispatchEvent(new Event('resize'))")

    def set_editing(self, editing):
        self.editor.set_visibility(editing)
        self.edit_button.set_visibility(not editing)
        self.preview.set_visibility(not editing or bool(self.cell.source.strip()))

    def run(self):
        self.page.activate(self.cell)
        if self.cell.kind == "markdown":
            self.set_editing(False)
        else:
            self.page.runtime.request_run([self.cell.id])

    def advance(self):
        self.run()
        cells = self.page.runtime.notebook.cells
        i = cells.index(self.cell) + 1
        if i < len(cells):
            self.page.focus(cells[i])

    def run_insert(self):
        self.run()
        self.page.insert(self.cell, Cell())

    async def assist(self):
        self.page.activate(self.cell)
        await self.page.complete()

    def go_to_dependency(self):
        target = self.page.runtime.first_required_cell(self.cell)
        if target is not None:
            self.page.focus(target)

    def refresh(self, index):
        cell, runtime = self.cell, self.page.runtime
        self.position.set_text(str(index + 1))
        if cell.kind != "code":
            return
        running = runtime.running_cell == cell.id
        self.count.set_text("[*]" if running else f"[{cell.execution_count or ' '}]")
        state = cell.execution.get("state")
        stale = runtime.is_stale(cell.id)
        earlier = runtime.first_required_cell(cell) if stale and not running else None
        self.required.set_visibility(earlier is not None and earlier is not cell)
        if earlier is not None and earlier is not cell:
            self.required.set_text(nb("required", number=runtime.notebook.cells.index(earlier) + 1))
        label, color = nb("never"), "muted"
        if running:
            label, color = tr("notebooks.running_73989d"), "run"
        elif runtime.is_queued(cell.id):
            label = tr("notebooks.33d30632848d")
        elif state == "interrupted":
            label, color = nb("stop"), "stale"
        elif stale:
            label, color = nb("stale"), "stale"
        elif state == "failed" or any(
            o.get("output_type") == "error" for o in cell.outputs
        ):
            label, color = nb("fail"), "error"
        elif state == "ok":
            label, color = (
                (nb("done") if runtime.ran_here(cell.id) else nb("old")),
                "success",
            )
        elif cell.outputs:
            label = nb("old")
        if cell.reactive:
            label = join_text(" · ", [label, tr("notebooks.2ca03e4b0e9e")])
        self.status.set_text(label)
        self.status.style(f"color:var(--nb-{color})")
        self.fold.set_visibility(bool(cell.outputs))
        token = (
            cell.execution.get("id"),
            tuple((id(o), len(o.get("text", ""))) for o in cell.outputs),
        )
        if self.last_output == token:
            return
        self.last_output = token
        self.outputs.clear()
        with self.outputs:
            for output in cell.outputs:
                render_output(output, cell.id, runtime.name)
                payload = (output.get("data") or {}).get(PUBLISHED_MIME)
                if payload:
                    from dbvisual.app.publication_ui import publication_controls

                    publication_controls(runtime, cell, payload)


class _NotebookPage:
    def __init__(self, runtime: NotebookRuntime):
        self.runtime = runtime
        self.views = {}
        self.history = []
        self.future = []
        self._pending = set()
        self._all_pending = False
        self._review_pending = False
        self.draft_due = None
        self.active = None
        notebook = runtime.notebook
        ui.add_css("""
            .nb-cell {border-left:3px solid transparent!important;transition:border-color .15s;
                --nb-muted:#526174; --nb-run:#0369a1; --nb-stale:#9a4707;
                --nb-error:#b91c1c; --nb-success:#04715e}
            .body--dark .nb-cell {--nb-muted:#cbd5e1; --nb-run:#7dd3fc; --nb-stale:#fcd34d;
                --nb-error:#fca5a5; --nb-success:#6ee7b7}
            .body--dark .nb-cell:is(.nb-active,:focus-within) {border-left-color:#7dd3fc!important}
            .nb-required .q-btn__content {flex-wrap:nowrap; white-space:nowrap}
            @media (max-width:560px) {
                .nb-cell-head {flex-wrap:wrap!important}
                .nb-cell-head .nb-status {order:1; flex-basis:100%}
                .nb-cell-head .nb-required {margin-left:auto}
                .nb-cell-head > :nth-child(3) {margin-right:auto}
            }
            .nb-cell.nb-active,.nb-cell:focus-within {border-left-color:var(--q-primary)!important;box-shadow:0 0 0 1px #0284c75c!important}
            .nb-jump .q-field__control, .nb-jump .q-field__native,
            .nb-jump .q-field__marginal {height:40px!important; min-height:40px!important}
            .nb-empty:empty {display:none!important}
            .nb-bar {container: notebook-actions / inline-size}
            @container notebook-actions (max-width:840px) {
                .nb-bar .q-btn {padding:2px 3px!important}
            }
            @container notebook-actions (max-width:720px) {
                .nb-bar .q-btn {min-width:24px!important}
            }
            @media (max-width:760px), (max-height:500px) {
                .nb-jump {width: min(42vw, 168px)}
                .nb-bar {position:static!important}
            }
            .nb-cell .cm-scroller {max-height:min(412px, 52vh)}
            .nb-cell {scroll-margin-block: 5rem 1rem}
            .nb-cell .nicegui-markdown h1 {font-size:1.55rem;line-height:1.25;margin:.4rem 0}
            .nb-cell .nicegui-markdown p {margin:.3rem 0}
            .nb-cell .cm-editor {font-size:14px}
            .nb-cell .nicegui-codemirror {border-color:#94a3b8}
            .nb-cell .cm-editor.cm-focused {outline:2px solid #0284c7;outline-offset:-1px}
            .nb-cell .cm-editor {scroll-margin-block:6rem 3rem}
            @container notebook-actions (max-width:1060px) {
                .nb-range .q-btn__content > span {max-width:0; overflow:hidden; white-space:nowrap}
                .nb-range .q-icon {margin:0!important}
            }
            .nb-bar .q-btn {min-width:28px;min-height:28px}
            .nb-bar {position:sticky;top:0;z-index:3;background:var(--q-dark-page,#fff);padding:4px 0}
            .body--light .nb-bar,body:not(.body--dark) .nb-bar {background:white}
            .nb-chart {resize:vertical;min-height:180px;overflow:auto}
        """)
        with ui.row().classes("w-full items-center gap-2"):
            editor_title(runtime.name, "/notebooks", tr("notebooks.notebooks_251ce0"))
            self.saved = ui.label().classes("text-xs text-gray-500 grow")
            self._jump_pending = None
            self.jump = ui.select({}, label=tr("notebook.jump"), with_input=True,
                                  on_change=self.jump_to).props("dense outlined hide-bottom-space input-debounce=0").classes("w-48 nb-jump")
            self.kernel = ui.label("").props('role="status"').classes("text-sm")
        with ui.row().classes("w-full items-center gap-1"):
            self.input = ui.label("").classes("text-sm text-gray-600")
            if notebook.source:
                path = (
                    "/reports/" if notebook.source["kind"] == "report" else "/sheets/"
                )
                _small(
                    "open_in_new",
                    nb("input"),
                    lambda: navigate(path + str(notebook.source["definition_id"])),
                )
        with ui.row().classes("nb-bar w-full items-center gap-1 flex-wrap"):
            ui.button(
                tr("notebooks.run_all_6b9099"),
                icon="playlist_play",
                on_click=self.run_all,
            ).props("dense no-caps")
            self.stop = _small(
                "stop", tr("notebooks.interrupt_d5db45"), runtime.interrupt
            ).props("color=negative")
            _small("restart_alt", tr("notebooks.restart_kernel_816b00"), self.restart)
            _small("replay", nb("clean"), self.restart_all)
            for below, icon, key in (
                (False, "vertical_align_top", "until"),
                (True, "vertical_align_bottom", "from"),
            ):
                button = ui.button(
                    nb(key), icon=icon, on_click=lambda b=below: self.range_run(b)
                ).props("flat dense no-caps").classes("nb-range")
                button.props["aria-label"] = nb(key)
                button.props["title"] = nb(key)
            self.undo = _small(
                "undo", nb("undo"), lambda: self.restore(self.history, self.future)
            )
            self.redo = _small(
                "redo", nb("redo"), lambda: self.restore(self.future, self.history)
            )
            _small(
                "arrow_upward",
                tr("notebooks.move_cell_up_d31dfc"),
                lambda: self.move(-1),
            )
            _small(
                "arrow_downward",
                tr("notebooks.move_cell_down_8b3ed7"),
                lambda: self.move(1),
            )
            _small("content_copy", nb("dup"), self.duplicate)
            _small("delete", tr("notebooks.delete_cell_1d3a39"), self.delete)
            _small(
                "layers_clear",
                tr("notebooks.clear_outputs_54823e"),
                self.clear_outputs,
            )
            _small("data_object", nb("vars"), self.inspect)
            ui.button("dbv.", on_click=self.complete).props(
                "dense flat no-caps"
            ).tooltip(nb("assist") + " · Ctrl+Space")
            ui.space()
            ui.button(tr("common.save"), icon="save", on_click=self.save).props(
                "dense outline no-caps"
            )
            _small("download", tr("notebooks.export_ipynb_cef584"), self.export)
        self.problem = (
            ui.label("").props('role="alert"').classes("text-sm text-red-700 nb-empty")
        )
        self.reviews = ui.column().classes("w-full gap-2 nb-empty")
        draft = recover_draft(runtime.name, notebook)
        if draft is not None:
            with ui.row().classes("items-center") as prompt:
                ui.button(nb("recover"), on_click=lambda: self.recover(draft, prompt))
                ui.button(nb("discard"), on_click=lambda: self.discard(prompt)).props(
                    "flat"
                )
        self.cells = ui.column().classes("w-full gap-2")
        with ui.row().classes("gap-2 items-center"):
            ui.button(
                tr("notebooks.python_cell_a47423"),
                icon="add",
                on_click=lambda: self.insert(None, Cell()),
            ).props("outline size=sm")
            ui.button(
                tr("notebooks.markdown_cell_ed27b3"),
                icon="add",
                on_click=lambda: self.insert(None, Cell(kind="markdown")),
            ).props("outline size=sm")
            ui.label(nb("keys")).classes("text-xs")
        if not notebook.cells:
            notebook.cells.append(Cell())
        self.active = notebook.cells[0]
        self.render_cells(limit=6 if len(notebook.cells) > 12 else None)
        if len(self.views) < len(notebook.cells):
            # Leave the initial websocket handshake and the first visible cells
            # responsive while the remaining CodeMirror views mount.
            # Selecting an option before the first client acknowledgement can
            # deliver a stale selection while the editor list is still mounting.
            self.jump.set_visibility(False)
            self.progress = ui.linear_progress(
                value=len(self.views) / len(notebook.cells)
            ).classes("w-full")
            self.mount_timer = ui.timer(0.2, self.mount_more)
        self.render_reviews()
        self.update_state()
        runtime.listeners.append(self.on_runtime)
        ui.timer(0.2, self.flush)
        ui.context.client.on_delete(self.autosave)

    def on_runtime(self, what, cell_id):
        if what == "cell" and cell_id:
            self._pending.add(cell_id)
        else:
            self._all_pending = True
            if what == "proposals":
                self._review_pending = True

    def edited(self):
        self.runtime.touch()
        self.draft_due = time.monotonic() + 0.65
        self._all_pending = True

    def autosave(self):
        if self.draft_due is None:
            return
        self.draft_due = None
        if not self.runtime.dirty:
            return
        try:
            save_draft(self.runtime.name, self.runtime.notebook)
            if not self.runtime.closed:
                self.saved.set_text(nb("draft"))
        except OSError as exc:
            if not self.runtime.closed:
                self.saved.set_text(
                    tr("notebooks.the_notebook_could_not_be_saved_exc_e4333c", exc=exc)
                )

    def discard(self, prompt):
        discard_draft(self.runtime.name)
        prompt.delete()

    def recover(self, draft, prompt):
        self.checkpoint()
        self.runtime.interrupt()
        self.runtime.notebook.cells[:] = draft or [Cell()]
        self.render_cells()
        self.focus(self.runtime.notebook.cells[0])
        prompt.delete()

    def flush(self):
        if self._review_pending:
            self._review_pending = False
            self.render_reviews()
        if self._all_pending:
            self._all_pending = False
            self.update_state()
            self._pending.update(self.views)
        if self._pending:
            self.index_cells()
            for i, cell in enumerate(self.runtime.notebook.cells):
                if cell.id in self._pending and cell.id in self.views:
                    self.views[cell.id].refresh(i)
            self._pending.clear()
        if self.draft_due and self.draft_due <= time.monotonic():
            self.autosave()

    def update_state(self):
        runtime = self.runtime
        self.kernel.set_text(_STATES.get(runtime.state, runtime.state))
        self.problem.set_text(runtime.problem)
        self.input.set_text(
            tr(
                "notebooks.input_dbv_read_runtime_input_text_f78a16",
                runtime_input_text=runtime.input_text,
            )
        )
        self.stop.set_enabled(runtime.state in ("starting", "busy"))
        self.saved.set_text(nb("modified") if runtime.dirty else "")

    def jump_to(self, event):
        target = self.runtime.notebook.cell(event.value) if event.value else None
        if target is not None:
            self.jump.value = None
            self._jump_pending = target.id
            self.finish_jump()

    def finish_jump(self):
        # Wait for the requested editor without forcing all remaining cells
        # to mount in one websocket update. A newer selection replaces this one.
        key = self._jump_pending
        if key is not None and key in self.views:
            self._jump_pending = None
            self.focus(self.views[key].cell)

    def index_cells(self):
        if not hasattr(self, "jump"):
            return
        labels = {}
        for i, cell in enumerate(self.runtime.notebook.cells, 1):
            title = cell.source.strip().split("\n", 1)[0][:55] or cell.kind
            labels[cell.id] = f"{i} · {title}"
        if labels != self.jump.options:
            self.jump.set_options(labels, value=None)

    def activate(self, cell):
        if self.active is cell:
            return
        self._jump_pending = None
        if self.active and self.active.id in self.views:
            self.views[self.active.id].card.classes(remove="nb-active")
        self.active = cell
        self.views[cell.id].card.classes(add="nb-active")

    def focus(self, cell):
        if cell.id not in self.views:
            self.render_cells()
        self.activate(cell)
        view = self.views[cell.id]
        if cell.kind == "markdown":
            view.set_editing(True)
        ui.run_javascript(f"""requestAnimationFrame(async()=>{{
            const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve))
            const deadline = performance.now() + 5000
            while (performance.now() < deadline) {{
                const el = getElement({view.editor.id})
                if (el?.editorPromise) await el.editorPromise
                const editor = el?.editor
                if (editor?.dom?.isConnected) {{
                    if (!editor.dom.closest('.nb-active')) return
                    editor.focus()
                    editor.dom.scrollIntoView({{block:"nearest"}})
                    return
                }}
                await nextFrame()
            }}
        }})""")

    async def mount_more(self):
        # Wait for the browser to paint the previous group before adding more.
        try:
            await ui.run_javascript(
                "new Promise(resolve => requestAnimationFrame(() => resolve(true)))",
                timeout=10,
            )
        except TimeoutError:
            return
        if self.runtime.closed:
            return
        cells = self.runtime.notebook.cells
        start = len(self.views)
        with self.cells:
            for index, cell in enumerate(cells[start : start + 12], start):
                view = self.views[cell.id] = _CellView(self, cell)
                view.refresh(index)
        self.finish_jump()
        if len(self.views) >= len(cells):
            self.mount_timer.cancel()
            self.progress.delete()
            self.jump.set_visibility(True)
        else:
            self.progress.set_value(len(self.views) / len(cells))

    def render_cells(self, limit=None):
        cells = self.runtime.notebook.cells[:limit]
        keep = {c.id: c for c in cells}
        for key, view in list(self.views.items()):
            if keep.get(key) is not view.cell:
                view.card.delete()
                del self.views[key]
        with self.cells:
            for index, cell in enumerate(cells):
                if cell.id not in self.views:
                    self.views[cell.id] = _CellView(self, cell)
                view = self.views[cell.id]
                if self.cells.default_slot.children[index] is not view.card:
                    view.card.move(self.cells, index)
                if self.active is cell:
                    view.card.classes(add="nb-active")
                view.refresh(index)
        self.index_cells()
        if getattr(self, "_jump_pending", None):
            if self.runtime.notebook.cell(self._jump_pending) is None:
                self._jump_pending = None
            else:
                self.finish_jump()
        self.undo.set_enabled(bool(self.history))
        self.redo.set_enabled(bool(self.future))

    def checkpoint(self):
        self.history.append((list(self.runtime.notebook.cells), self.active))
        del self.history[:-40]
        self.future.clear()
        self.edited()

    def restore(self, source, dest):
        if not source:
            return
        cells = self.runtime.notebook.cells
        dest.append((list(cells), self.active))
        restored, active = source.pop()
        if self.runtime.running_cell:
            self.runtime.interrupt()
        cells[:] = restored
        self.edited()
        self.render_cells()
        self.focus(active if active in cells else cells[0])

    def insert(self, after, new, before=False):
        cells = self.runtime.notebook.cells
        self.checkpoint()
        cells.insert(
            cells.index(after) + (0 if before else 1) if after else len(cells), new
        )
        self.render_cells()
        self.focus(new)

    def duplicate(self):
        self.insert(self.active, Cell(source=self.active.source, kind=self.active.kind))

    def move(self, step):
        cells = self.runtime.notebook.cells
        index = cells.index(self.active)
        if 0 <= index + step < len(cells):
            self.checkpoint()
            cells.insert(index + step, cells.pop(index))
            self.render_cells()
            self.focus(self.active)

    def delete(self):
        cell = self.active
        cells = self.runtime.notebook.cells
        self.checkpoint()
        if self.runtime.running_cell == cell.id or self.runtime.is_queued(cell.id):
            self.runtime.interrupt()
        index = cells.index(cell)
        cells.remove(cell)
        if not cells:
            cells.append(Cell())
        self.render_cells()
        self.focus(cells[min(index, len(cells) - 1)])

    def convert(self):
        cell = self.active
        self.checkpoint()
        if self.runtime.running_cell == cell.id or self.runtime.is_queued(cell.id):
            self.runtime.interrupt()
        cells = self.runtime.notebook.cells
        new = Cell(
            kind="code" if cell.kind == "markdown" else "markdown", source=cell.source
        )
        cells[cells.index(cell)] = new
        self.render_cells()
        self.focus(new)

    def options(self, cell):
        self.activate(cell)
        with ui.dialog() as dialog, ui.card().classes("gap-1"):

            def action(title, fn):
                def chosen():
                    dialog.close()
                    fn()

                ui.button(title, on_click=chosen).props("dense flat no-caps")

            action(nb("until"), lambda: self.range_run(False))
            action(nb("from"), lambda: self.range_run(True))
            action(nb("above"), lambda: self.insert(cell, Cell(kind=cell.kind), True))
            action(nb("dup"), self.duplicate)
            action(tr("notebooks.move_cell_up_d31dfc"), lambda: self.move(-1))
            action(tr("notebooks.move_cell_down_8b3ed7"), lambda: self.move(1))
            action(
                tr(
                    "notebooks.markdown_23e67f"
                    if cell.kind == "code"
                    else "notebooks.python_6e3604"
                ),
                self.convert,
            )
            if cell.kind == "code":

                def update(event):
                    cell.reactive = bool(event.value)
                    self.edited()

                ui.checkbox(
                    tr("notebooks.rerun_when_data_changes_bafe59"),
                    value=cell.reactive,
                    on_change=update,
                )
            action(tr("notebooks.delete_cell_1d3a39"), self.delete)
            action(tr("common.cancel"), lambda: None)
        dialog.on("hide", dialog.delete)
        dialog.open()

    def range_run(self, below):
        cells = self.runtime.notebook.cells
        index = cells.index(self.active)
        self.runtime.request_run(
            [c.id for c in (cells[index:] if below else cells[: index + 1])]
        )

    async def restart_all(self):
        targets = [(c.id, c.source) for c in self.runtime.notebook.cells]
        if await self.restart() and targets == [
            (c.id, c.source) for c in self.runtime.notebook.cells
        ]:
            await self.run_all()

    def inspect(self):
        with ui.dialog() as dialog, ui.card().classes("w-[540px] max-w-full"):
            ui.label(nb("vars")).classes("text-lg")
            ui.label(self.runtime.input_text)
            ui.label(" · ".join(self.runtime.available_fields)).classes("text-sm")
            for key, kind in sorted(self.runtime.variables.items()):
                ui.label(f"{key}    {kind}").classes(_MONO)
            ui.button("OK", on_click=dialog.close)
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def complete(self):
        if self.active.kind != "code":
            return
        editor = self.views[self.active.id].editor.id
        prefix = await ui.run_javascript(f"""(()=>{{
            const state=getElement({editor}).editor.state
            return state.sliceDoc(0,state.selection.main.head).match(/[\\w.]+$/)?.[0]||''
        }})()""")
        options = {
            "dbv.read()": nb("read"),
            "dbv.fields()": nb("fields"),
            'dbv.publish("result", rows)': nb("publish"),
            'dbv.publish_scalar("value", value)': nb("scalar"),
            'dbv.apply(rows, table="", key=[])': nb("apply"),
            **self.runtime.variables,
        }

        def put(value):
            ui.run_javascript(f"""(()=>{{
                const cm=getElement({editor}).editor
                const end=cm.state.selection.main.head
                const value={json.dumps(value)}
                const from=end-{len(prefix)}
                cm.dispatch({{changes:{{from,to:end,insert:value}},selection:{{anchor:from+value.length}}}})
                cm.focus()
            }})()""")

        matches = [name for name in options if name.startswith(prefix)]
        if len(matches) == 1:
            put(matches[0])
            return
        with ui.dialog() as dialog, ui.card().classes("max-w-full"):
            ui.label(nb("assist")).classes("text-base")
            if not matches:
                prefix = ""
            for name in matches or options:

                def choose(value=name):
                    dialog.close()
                    put(value)

                ui.button(name, on_click=choose).props("dense flat no-caps").classes(
                    "font-mono"
                )
                ui.label(options[name]).classes("text-xs")
        dialog.on("hide", dialog.delete)
        dialog.open()

    async def run_all(self) -> None:
        await self.runtime.run_cells([c.id for c in self.runtime.notebook.cells])

    async def clear_outputs(self):
        if not any(c.outputs or c.execution_count for c in self.runtime.notebook.cells):
            return
        label = tr("notebooks.clear_outputs_54823e")
        if await confirm(label, nb("clear_warning"), label):
            self.runtime.clear_outputs()
            self.update_state()

    async def restart(self):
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
            return True

    def save(self) -> None:
        try:
            self.runtime.save()
            self.draft_due = None
            self.update_state()
        except (OSError, NotebookError) as exc:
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
        if self.reviews.is_deleted:
            return
        # The completion notice and its review card must represent the same state.
        if self._review_pending:
            self._review_pending = False
            self.render_reviews()
        with self.reviews:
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
def notebook_editor(name: str, session: str = "", cell: str = "") -> None:
    """Edit and run one notebook. Opening it runs no cell."""
    with frame(active="/notebooks"):
        try:
            notebook = load_notebook(name)
        except NotebookError as exc:
            ui.label(str(exc)).classes("text-red-600")
            ui.button(
                tr("notebooks.back_b52b36"),
                on_click=lambda: navigate("/notebooks"),
            ).props("flat")
            return
        live = get_session(session) if session else None
        if live is not None and live.identity != get_identity():
            live = None  # opened under another identity: use the saved input
        from dbvisual.app.catalog import binding
        from dbvisual.app.workspace import bind

        source_id = (
            live.source.definition_id
            if live
            else (notebook.source or {}).get("definition_id")
        )
        if source_id:
            source = get_state().store.get_definition(source_id)
            if source:
                bind(binding(source).get("connection_id"))
        try:
            runtime = open_runtime(get_state(), name, notebook, live)
        except NotebookError as exc:
            ui.label(str(exc)).classes("text-negative").props("role=alert")
            ui.button(tr("notebooks.back_b52b36"), on_click=lambda: navigate("/notebooks"))
            return
        ui.context.client.on_delete(runtime.close)
        guard_unsaved(lambda: runtime.dirty)
        from dbvisual.app.workspace import current

        if tab := current():
            tab.assistant_code = lambda: {
                str(i + 1): c.source
                for i, c in enumerate(notebook.cells)
                if c.kind == "code"
            }
        editor = _NotebookPage(runtime)
        if cell and notebook.cell(cell) and cell not in editor.views:
            editor.render_cells()
        if cell in editor.views:
            ident = editor.views[cell].count.id
            ui.timer(
                0.4,
                lambda: ui.run_javascript(f"getHtmlElement({ident})?.scrollIntoView()"),
                once=True,
            )
        if tab:

            def append_draft(code):
                editor.insert(None, Cell(source=code, reactive=False))

            tab.assistant_append = append_draft
