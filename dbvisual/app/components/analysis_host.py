"""Hosts a live analysis in an editor page: the Analyze button and its layouts.

The same host is used by the Sheet and the Report page, so both get the same
three presentations of one live analysis (LA-01):

* **beside the data** on a wide window - the panel shares the row with the grid;
* **a resizable split** on desktop and small windows; phone controls switch
  between the mounted data and analysis panes without replacing their state;
* **another window** - a native window in the desktop application, a browser tab
  in web mode. It is a different client subscribed to the same session.

Opening, closing or detaching the panel never touches the editor: its draft, its
selection and its filters stay as they are. The session ends when the editor
page goes away; detached views then say that the live link ended.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import multiprocessing
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from nicegui import app, ui

from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.analysis.persist import delete_analysis, save_analysis, saved_analyses
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.analysis.sources import default_analysis
from dbvisual.app.components.analysis_view import AnalysisView
from dbvisual.app.components.common import confirm
from dbvisual.app.identity import get_identity
from dbvisual.app.notebook_store import (
    create_notebook,
    list_notebooks,
    notebook_url,
)
from dbvisual.app.state import get_state
from dbvisual.core.rowstream import Rows
from dbvisual.notebook.document import NotebookError

_CSS = """
.dbv-split { display: flex; gap: 8px; width: 100%; align-items: flex-start; --data-share:66%; }
.dbv-split > .dbv-data { flex:1 1 var(--data-share); min-width:0; }
.dbv-split > .dbv-analysis { flex:1 1 calc(100% - var(--data-share)); min-width:0; max-height:72vh; overflow:auto; }
.dbv-divider { align-self:stretch; width:8px; cursor:col-resize; background:#94a3b8; border-radius:4px; }
.dbv-split:not(.analysing) > .dbv-divider { display:none; }
.dbv-split.presenting > .dbv-data, .dbv-split.presenting > .dbv-divider { display:none; }
.dbv-split.presenting > .dbv-analysis { max-height:none; }
.dbv-layout-phone { display:none; }
.dbv-analysis .nicegui-echart:not(.dbv-export-chart) { height:min(36vh,340px) !important; min-height:180px; }
.dbv-analysis .q-tab__icon { display:none; }
.dbv-analysis .q-tab { min-height:32px; padding:4px 8px; }
.dbv-split.presenting .nicegui-echart:not(.dbv-export-chart) { height:60vh !important; }
.dbv-split:not(.analysing) > .dbv-analysis { display: none; }
@media (max-width:600px) {
 .dbv-layout-phone { display:flex; }
 .dbv-split > .dbv-divider { display:none; }
 .dbv-split.analysing:not(.phone-data) > .dbv-data { display:none; }
 .dbv-split.analysing.phone-data > .dbv-analysis { display:none; }
 .dbv-split > .dbv-analysis { max-height:none; }
}
"""


def _native_window(url: str, title: str) -> None:
    """Entry point of the process that shows a detached native window."""
    import webview

    webview.create_window(title, url, width=1100, height=780)
    webview.start()


def open_detached(path: str, title: str) -> None:
    """Show ``path`` in another window: native on the desktop, a tab in web mode."""
    if app.native.main_window is None:
        ui.navigate.to(path, new_tab=True)
        return
    base = next(iter(app.urls), None)
    if base is None:
        ui.notify(
            tr("analysis_host.the_application_address_is_not_known_yet_d6d672"),
            type="warning",
        )
        return
    # A separate process owns the extra window: it can be moved to another
    # monitor and closed without affecting the main window.
    multiprocessing.Process(
        target=_native_window, args=(f"{base}{path}", title), daemon=True
    ).start()


class AnalysisHost:
    """One editor's analysis: session, panel, saved analyses and windows."""

    def __init__(
        self,
        definition: dict[str, Any],
        source: Any,
        on_data: Callable[[AnalysisSession], Any] | None = None,
    ) -> None:
        self.definition = definition
        self.source = source
        # Set by the editor: shows the search, column filters, sort and
        # selection an analysis was saved with (``apply_view(analysis)``).
        self.apply_view: Callable[[AnalysisSpec], Any] | None = None
        # Called with the session after each revision, so an editor whose grid
        # shows the same rows (a report) can follow rereads.
        self._on_data = on_data
        self.session: AnalysisSession | None = None
        self._view: AnalysisView | None = None
        self._split: ui.element | None = None
        self._panel: ui.element | None = None
        ui.add_css(_CSS)
        ui.context.client.on_delete(self.close)

    # -- placement in the page ------------------------------------------------

    def button(self) -> None:
        """The visible **Analyze** button, with the saved analyses in its menu."""
        with ui.dropdown_button(
            tr("help.0e524de0b822"),
            icon="query_stats",
            split=True,
            on_click=lambda: self.open(),
        ).props("outline") as self._button:
            self._menu = ui.column().classes("gap-0 min-w-[220px]")
        self._button.on("before-show", lambda: self._render_menu())
        self._render_menu()

    def _render_menu(self) -> None:
        self._menu.clear()
        with self._menu:
            saved = saved_analyses(get_state(), self.definition["id"])
            for analysis in saved:
                with ui.row().classes(
                    "w-full items-center justify-between no-wrap px-2"
                ):
                    ui.button(
                        analysis.name,
                        on_click=lambda a=analysis: self.open(a, restore_view=True),
                    ).props("flat no-caps align=left").classes("grow")
                    ui.button(
                        icon="delete", on_click=lambda a=analysis: self._delete(a)
                    ).props(
                        f'flat dense size=sm color=negative aria-label="Delete analysis {analysis.name}"'
                    )
            if not saved:
                ui.label(tr("analysis_host.no_saved_analyses_yet_7b9c02")).classes(
                    "text-sm text-gray-500 p-2"
                )
            ui.separator()
            ui.button(
                tr("analysis_host.new_analysis_3874bb"),
                icon="add",
                on_click=lambda: self.open(new=True),
            ).props("flat no-caps")

    @contextmanager
    def layout(self):
        """Wrap the editor's data area; the analysis panel is placed beside it."""
        with ui.row().classes("dbv-layout-phone gap-2"):
            ui.button(
                tr("analysis_host.data_e5e429"),
                on_click=lambda: self._split.classes(add="phone-data"),
            ).props("outline")
            ui.button(
                tr("analysis_host.analysis_62c7fc"),
                on_click=lambda: self._split.classes(remove="phone-data"),
            ).props("outline")
        with ui.element("div").classes("dbv-split") as self._split:
            with ui.column().classes("dbv-data gap-2"):
                yield
            divider = (
                ui.element("div")
                .classes("dbv-divider")
                .props(
                    'role="separator" tabindex="0" aria-label="Resize data and analysis" aria-orientation="vertical"'
                )
            )
            self._panel = ui.column().classes("dbv-analysis gap-2")
        divider.on(
            "pointerdown",
            js_handler="""e => {
          const bar=e.currentTarget, split=bar.parentElement;
          bar.setPointerCapture(e.pointerId);
          bar.onpointermove=ev=>{const r=split.getBoundingClientRect();split.style.setProperty('--data-share',Math.max(25,Math.min(80,100*(ev.clientX-r.left)/r.width))+'%');window.dispatchEvent(new Event('resize'));};
          bar.onpointerup=()=>{bar.onpointermove=null;};
        }""",
        )
        divider.on(
            "keydown",
            js_handler="""e => {
          if(!['ArrowLeft','ArrowRight'].includes(e.key))return;e.preventDefault();
          const s=e.currentTarget.parentElement;
          const p=parseFloat(s.style.getPropertyValue('--data-share')||'66');
          s.style.setProperty('--data-share',Math.max(25,Math.min(80,p+(e.key==='ArrowRight'?5:-5)))+'%');window.dispatchEvent(new Event('resize'));
        }""",
        )

    # -- session --------------------------------------------------------------

    def _new_name(self) -> str:
        taken = {a.name for a in saved_analyses(get_state(), self.definition["id"])}
        number = 1
        while f"Analysis {number}" in taken:
            number += 1
        return f"Analysis {number}"

    async def open_saved(self, analysis_id: str) -> None:
        """Open the saved analysis with this id, with the view it was saved with."""
        saved = saved_analyses(get_state(), self.definition["id"])
        found = next((a for a in saved if a.id == analysis_id), None)
        if found is None:
            ui.notify(
                tr("analysis_host.that_saved_analysis_no_longer_exists_903a11"),
                type="warning",
            )
            return
        await self.open(found, restore_view=True)

    async def open(
        self,
        analysis: AnalysisSpec | None = None,
        new: bool = False,
        restore_view: bool = False,
    ) -> None:
        """Open the panel on ``analysis`` (a saved one), or on the current one.

        ``restore_view`` also shows the search, column filters, sort and
        selection the analysis was saved with. It is used when the user picks
        an analysis by name; the plain Analyze button leaves the editor's view
        as it is.
        """
        if analysis is not None and not analysis.editable:
            ui.notify(
                tr("analysis_host.this_analysis_was_saved_by_a_newer_df53bc"),
                type="warning",
            )
            return
        replace = analysis is not None or new
        if self.session is not None and replace:
            if self.session.dirty and not await confirm(
                tr("analysis_host.open_another_analysis_104997"),
                tr(
                    "analysis_host.the_changes_to_self_session_analysis_name_1d816f",
                    self_session_analysis_name=self.session.analysis.name,
                ),
                tr("analysis_host.discard_changes_fa8fc0"),
            ):
                return
            self.session.end(tr("analysis_host.61e45dffa22a"))
            self.session = None
        if self.session is None:
            chosen = analysis.model_copy(deep=True) if analysis else None
            if chosen is None and not new:
                saved = saved_analyses(get_state(), self.definition["id"])
                chosen = next(
                    (a.model_copy(deep=True) for a in saved if a.editable), None
                )
            self.session = AnalysisSession(
                self.source,
                chosen or AnalysisSpec(name=self._new_name()),
                get_identity(),
            )
            if self._on_data is not None:
                self.session.subscribe(self._on_data)
            await self.session.refresh()
            if chosen is None and self.session.committed is not None:
                self._suggest(self.session.committed)
                await self.session.touch()
            if restore_view and chosen is not None and self.apply_view is not None:
                saved_view = (
                    chosen.search,
                    chosen.column_filters,
                    chosen.sort,
                    chosen.selected_keys,
                )
                if any(saved_view):
                    self.apply_view(chosen)
                    ui.notify(
                        tr(
                            "analysis_host.the_search_filters_and_sort_saved_with_69cc3b"
                        ),
                        type="info",
                    )
        self._show_panel()

    def _suggest(self, rows: Rows) -> None:
        """Give a brand-new analysis a first chart from the data it found."""
        suggestion = default_analysis(
            rows, self.source.key_fields, self.session.analysis.name
        )
        self.session.analysis.chart = suggestion.chart

    def _show_panel(self) -> None:
        if self._panel is None or self._split is None or self.session is None:
            return
        self._panel.clear()
        with self._panel:

            def presentation():
                if "presenting" in self._split.classes:
                    self._split.classes(remove="presenting")
                    expand.set_text(tr("analysis_host.expand_analysis_e6122c"))
                else:
                    self._split.classes(add="presenting")
                    expand.set_text(tr("analysis_host.restore_layout_17676e"))
                ui.run_javascript("window.dispatchEvent(new Event('resize'))")

            expand = ui.button(
                tr("analysis_host.expand_analysis_e6122c"),
                icon="fullscreen",
                on_click=presentation,
            ).props("flat size=sm")
            self._view = AnalysisView(
                self.session,
                on_save=None if self.definition.get("temporary") else self._save,
                on_open_window=self._open_window,
                on_open_notebook=self._open_notebook,
                on_close=self.hide,
            )
        self._split.classes(add="analysing", remove="phone-data")

    def hide(self) -> None:
        """Close the panel; the editor, its draft and the session are untouched."""
        if self._split is not None:
            self._split.classes(remove="analysing")
        if self._view is not None:
            self._view._unsubscribe()
            self._view = None
        if self._panel is not None:
            self._panel.clear()

    def _open_window(self) -> None:
        if self.session is not None:
            open_detached(
                f"/analysis/{self.session.id}",
                f"{self.session.analysis.name} — {self.source.title}",
            )

    async def _open_notebook(self) -> None:
        """Choose a notebook, or name a new one, and open it on this analysis.

        The notebook opens in another window (a tab in web mode), so the editor
        stays open and the notebook reads its live rows, unsaved edits included.
        """
        if self.session is None:
            return
        existing = [info.name for info in list_notebooks()]
        with ui.dialog() as dialog, ui.card().classes("w-[440px] max-w-full gap-2"):
            ui.label(tr("analysis_host.open_in_notebook_2d050a")).classes(
                "text-lg font-semibold"
            )
            ui.label(
                tr("analysis_host.the_notebook_reads_the_rows_of_this_2b2cba")
            ).classes("text-sm text-gray-600")
            chosen = ui.select(
                existing,
                label=tr("analysis_host.existing_notebook_e7d056"),
                clearable=True,
            ).classes("w-full")
            chosen.set_visibility(bool(existing))
            name = ui.input(
                tr("analysis_host.or_the_name_of_a_new_notebook_7a29bd"),
                value="" if existing else f"{self.source.title} notebook",
            ).classes("w-full")
            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(
                    tr("common.cancel"), on_click=lambda: dialog.submit(False)
                ).props("flat")
                ui.button(
                    tr("analysis_host.open_cf9b77"),
                    on_click=lambda: dialog.submit(True),
                ).props("color=primary")
        confirmed = await dialog
        target, new_name = chosen.value, (name.value or "").strip()
        dialog.delete()
        if not confirmed or self.session is None:
            return
        if new_name:
            binding = {
                "kind": self.source.kind,
                "definition_id": self.source.definition_id,
            }
            try:
                target = create_notebook(new_name, binding)
            except NotebookError as exc:
                ui.notify(str(exc), type="warning")
                return
        if not target:
            ui.notify(
                tr("analysis_host.choose_a_notebook_or_type_a_name_fd8d39"),
                type="warning",
            )
            return
        open_detached(notebook_url(target, self.session.id), target)

    def _save(self) -> str | None:
        if self.session is None:
            return tr("analysis_host.98be5b12a671")
        # The view is saved with the analysis: search, column filters and sort,
        # and the selection when rows have a stable key (LA-10).
        analysis, view = self.session.analysis, self.source.view_state()
        snapshot = self.session.snapshot
        stable = snapshot is not None and snapshot.revision.stable_keys
        analysis.search = view.search
        analysis.column_filters = {k: v for k, v in view.column_filters.items() if v}
        analysis.sort = [dict(rule) for rule in view.sort]
        analysis.selected_keys = sorted(view.selected_keys) if stable else []
        from dbvisual.app.workspace import refresh
        problem = save_analysis(get_state(), self.definition, analysis)
        if not problem:
            refresh()
        return problem

    async def _delete(self, analysis: AnalysisSpec) -> None:
        if not await confirm(
            tr(
                "analysis_host.delete_analysis_analysis_name_dfc54f",
                analysis_name=analysis.name,
            ),
            tr("analysis_host.its_chart_calculated_columns_and_settings_are_933bfd"),
            tr("analysis_host.delete_f6fdbe"),
        ):
            return
        problem = delete_analysis(get_state(), self.definition, analysis.id)
        if problem:
            ui.notify(problem, type="negative")
            return
        if self.session is not None and self.session.analysis.id == analysis.id:
            self.hide()
            self.session.end(tr("analysis_host.4320d52e048f"))
            self.session = None
        self._render_menu()
        from dbvisual.app.workspace import refresh
        refresh()

    # -- called by the editor -------------------------------------------------

    def changed(self, reload: bool = False) -> None:
        """The editor changed: recompute, or reread when the query itself changed."""
        if self.session is not None and not self.session.ended:
            self.session.request(reload=reload)

    def close(self) -> None:
        """The editor page is gone: end the live link."""
        if self.session is not None:
            self.session.end()
            self.session = None


def register_shutdown(callback: Callable[[], None]) -> None:
    """Run ``callback`` when the application stops (ends every live session)."""
    app.on_shutdown(callback)
