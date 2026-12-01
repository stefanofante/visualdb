"""The analysis panel: Charts, Statistics and Formulas for a live session.

One :class:`AnalysisView` is built for each place an analysis is shown: beside
the grid, as a full page on a small screen, or in a detached window or tab (a
different browser client). All of them subscribe to the same
:class:`~dbvisual.app.analysis.session.AnalysisSession`, so they always draw the
same revision; any change made in one view is a change to the shared analysis
and reaches the others at once.

There is no Generate or Reload step: every control changes the analysis and the
chart, the statistics and the counts follow. The chart element is updated in
place, which keeps the zoom and the keyboard focus during ordinary updates.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from dbvisual.app.analysis.export import (
    freeze,
    rows_csv,
    rows_tsv,
    scope_summary,
    write_html,
    write_xlsx,
)
from dbvisual.app.analysis.fields import compute, identifier_map, preview
from dbvisual.app.analysis.model import (
    FieldRef,
    FormulaField,
    LabelPin,
    Sensitivity,
    Series,
)
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.analysis.stats import display
from dbvisual.app.analysis.uncertainty import METHOD_LABELS, sensitivity
from dbvisual.app.exports import spreadsheet_csv
from dbvisual.app.formula import function_names

_SCOPES = {
    "all": "All filtered rows",
    "page": "Current page",
    "selected": "Selected rows",
}
_TYPES = {
    "column": "Columns",
    "bar": "Horizontal bars",
    "line": "Line / time series",
    "scatter": "XY scatter",
    "histogram": "Histogram",
    "pie": "Pie",
}
_AGGREGATES = {
    "none": "As is",
    "sum": "Sum",
    "mean": "Mean",
    "median": "Median",
    "min": "Minimum",
    "max": "Maximum",
    "count": "Count",
}
_TRENDS = {
    "none": "None",
    "linear": "Linear",
    "logarithmic": "Logarithmic",
    "exponential": "Exponential",
    "power": "Power",
    "polynomial": "Polynomial",
    "moving_average": "Moving average",
}
_UNCERTAINTIES = {"none": "None", **METHOD_LABELS}
_LABEL_MODES = {
    "none": "None",
    "all": "All points",
    "last": "Last point",
    "extrema": "Highest and lowest",
    "pinned": "Chosen points",
}
_LABEL_CONTENT = {
    "value": "Value",
    "category": "Category",
    "percent": "Percentage of the total",
    "category_value_percent": "Category, value and percentage",
    "field": "A field",
}
_ELEMENTS = {
    "title": "Chart title",
    "legend": "Legend",
    "gridlines": "Gridlines",
    "labels": "Data labels",
    "trend": "Trend lines",
    "error_bars": "Error bars",
}


class AnalysisView:
    """One presentation of a live analysis."""

    def __init__(
        self,
        session: AnalysisSession,
        *,
        detached: bool = False,
        on_save: Callable[[], str | None] | None = None,
        on_open_window: Callable[[], Any] | None = None,
        on_open_notebook: Callable[[], Any] | None = None,
        on_close: Callable[[], Any] | None = None,
    ) -> None:
        self.session = session
        self.detached = detached
        self._on_save = on_save
        self._on_open_window = on_open_window
        self._on_open_notebook = on_open_notebook
        self._on_close = on_close
        self._chart: ui.echart | None = None
        self._displayed = None
        self._display_history = {}
        self._series_count = -1
        self._build()
        self._unsubscribe = session.subscribe(self._on_revision)
        # Stop listening when this page goes away; the session keeps running
        # for its other views.
        ui.context.client.on_delete(self._unsubscribe)
        self._on_revision(session)

    # -- helpers --------------------------------------------------------------

    @property
    def analysis(self):
        return self.session.analysis

    def _fields(self) -> list[str]:
        snapshot = self.session.snapshot
        return list(snapshot.revision.fields) if snapshot else []

    def _ref(self, name: str | None) -> FieldRef | None:
        """A reference for a field name: by id when it is a calculated column."""
        if not name:
            return None
        formula = next((f for f in self.analysis.formulas if f.name == name), None)
        return FieldRef.formula(formula.id) if formula else FieldRef.source(name)

    def _name(self, ref: FieldRef | None) -> str | None:
        if ref is None:
            return None
        if ref.kind == "source":
            return ref.ref
        formula = self.analysis.formula_by_id(ref.ref)
        return formula.name if formula else None

    async def _changed(self) -> None:
        """A setting changed: recompute for every view of this analysis."""
        self.session.dirty = True
        await self.session.touch()

    # -- construction ---------------------------------------------------------

    def _build(self) -> None:
        with ui.column().classes("w-full gap-2") as self.root:
            with ui.expansion("Analysis settings", icon="settings").classes(
                "w-full"
            ) as self._analysis_settings:
                with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                    self._name_input = (
                        ui.input("Analysis", value=self.analysis.name)
                        .props("dense outlined")
                        .classes("w-56")
                    )
                    self._name_input.on("blur", self._rename)
                    self._scope = (
                        ui.select(
                            _SCOPES, value=self.analysis.scope, label="Rows analysed"
                        )
                        .props("dense outlined")
                        .classes("w-48")
                    )
                    self._scope.on_value_change(self._set_scope)
                    self._interval = (
                        ui.number(
                            "Reread every (s)",
                            value=self.analysis.refresh_seconds,
                            min=0,
                            max=3600,
                            precision=0,
                        )
                        .props("dense outlined")
                        .classes("w-36")
                        .tooltip(
                            "How often changes made elsewhere are looked for; 0 = never"
                        )
                    )
                    self._interval.on_value_change(self._set_interval)
                    if self._on_save is not None:
                        ui.button(
                            "Save analysis", icon="save", on_click=self._save
                        ).props("outline size=sm")
                    with ui.dropdown_button("Export rows", icon="download").props(
                        "outline size=sm"
                    ):
                        with ui.column().classes("gap-0 p-2 min-w-[260px]"):
                            # What will be exported, before the user chooses a format.
                            self._export_scope = (
                                ui.label("").props('role="note"').classes("text-xs")
                            )
                            ui.separator().classes("my-1")
                            for label, fmt in (
                                ("Rows (CSV)", "csv"),
                                ("Copy rows (TSV)", "tsv"),
                                ("Snapshot (HTML)", "html"),
                                ("Snapshot (Excel)", "xlsx"),
                            ):
                                ui.button(
                                    label,
                                    on_click=lambda fmt=fmt: self._export_rows(fmt),
                                ).props("flat no-caps align=left").classes("w-full")
                    if self._on_open_window is not None and not self.detached:
                        ui.button(
                            "Open in another window",
                            icon="open_in_new",
                            on_click=self._on_open_window,
                        ).props("outline size=sm")
                    if self._on_open_notebook is not None:
                        ui.button(
                            "Open in notebook",
                            icon="terminal",
                            on_click=self._on_open_notebook,
                        ).props("outline size=sm").tooltip(
                            "Read these rows from a Python notebook"
                        )
                    if self._on_close is not None:
                        ui.button(
                            "Back to data", icon="arrow_back", on_click=self._on_close
                        ).props("flat size=sm")
            with ui.row().classes("w-full items-center gap-2"):
                self._status = ui.label("").props('role="status"').classes("text-sm")
                self._preview = ui.badge("Preview", color="orange").tooltip(
                    "Includes edits that are not saved yet"
                )
                self._stale = ui.badge("Stale", color="red")
                self._busy = ui.spinner(size="xs")
                self._refreshed = ui.label("").classes(
                    "text-xs text-gray-500 hidden lg:block"
                )
            # Why a scope cannot be used with this result (LA-02).
            self._scope_note = ui.label("").classes("text-xs text-amber-700")
            with ui.tabs().classes("w-full") as tabs:
                charts = ui.tab("Charts", icon="insights")
                statistics = ui.tab("Statistics", icon="functions")
                formulas = ui.tab("Formulas", icon="calculate")
            with ui.tab_panels(tabs, value=charts).classes("w-full"):
                with ui.tab_panel(charts).classes("p-0 gap-2"):
                    self._build_chart_tab()
                with ui.tab_panel(statistics).classes("p-0 gap-2"):
                    self._build_statistics_tab()
                with ui.tab_panel(formulas).classes("p-0 gap-2"):
                    self._build_formula_tab()
            self._analysis_settings.move()

    async def _rename(self) -> None:
        name = (self._name_input.value or "").strip()
        if name and name != self.analysis.name:
            self.analysis.name = name
            await self._changed()

    async def _set_scope(self, event) -> None:
        if event.value != self.analysis.scope:
            self.analysis.scope = event.value
            await self._changed()

    def _set_interval(self, event) -> None:
        if (
            event.value is not None
            and int(event.value) != self.analysis.refresh_seconds
        ):
            self.analysis.refresh_seconds = max(0, int(event.value))
            self.session.dirty = True

    def _save(self) -> None:
        problem = self._on_save() if self._on_save else None
        if problem:
            ui.notify(problem, type="negative", multi_line=True)
        else:
            self.session.dirty = False
            ui.notify(f"Analysis “{self.analysis.name}” saved.", type="positive")

    # -- charts ---------------------------------------------------------------

    def _build_chart_tab(self) -> None:
        self._chart_summary = ui.label("").classes("text-xs max-h-20 overflow-auto")
        self._chart_box = ui.column().classes("w-full")
        ui.button(
            "Show chart data", icon="table_chart", on_click=self._show_chart_data
        ).props("outline size=sm")
        with ui.expansion("Chart context", icon="info").classes("w-full"):
            self._chart_context = ui.column().classes("w-full gap-0")
        with ui.expansion("Chart settings", icon="settings").classes("w-full"):
            chart = self.analysis.chart
            with ui.row().classes("w-full items-end gap-2 flex-wrap"):
                self._type = (
                    ui.select(_TYPES, value=chart.type, label="Chart type")
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._type.on_value_change(lambda e: self._set_chart("type", e.value))
                self._x = (
                    ui.select([], label="X axis / category", clearable=True)
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._x.on_value_change(
                    lambda e: self._set_chart("x", self._ref(e.value))
                )
                self._split = (
                    ui.select([], label="Split into series by", clearable=True)
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._split.on_value_change(
                    lambda e: self._set_chart("split_by", self._ref(e.value))
                )
                self._pie = (
                    ui.select({}, label="Pie shows")
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._pie.on_value_change(
                    lambda e: self._set_chart("pie_series", e.value)
                )
                with ui.button("Chart elements", icon="tune").props("outline size=sm"):
                    with (
                        ui.menu().props("auto-close=false"),
                        ui.column().classes("p-3 gap-1"),
                    ):
                        ui.label("Show").classes("text-sm font-semibold")
                        for key, label in _ELEMENTS.items():
                            ui.switch(
                                label, value=getattr(chart.elements, key)
                            ).on_value_change(
                                lambda e, key=key: self._set_element(key, e.value)
                            )
                        ui.separator()
                        ui.label("Axes").classes("text-sm font-semibold")
                        for axis, caption in (("x_axis", "X"), ("y_axis", "Y")):
                            current = getattr(chart, axis)
                            with ui.row().classes("items-center gap-2"):
                                ui.input(f"{caption} title", value=current.title).props(
                                    "dense"
                                ).classes("w-32").on(
                                    "blur",
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "title", e.sender.value
                                    ),
                                )
                                ui.input(f"{caption} unit", value=current.unit).props(
                                    "dense"
                                ).classes("w-20").on(
                                    "blur",
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "unit", e.sender.value
                                    ),
                                )
                                ui.switch("Log", value=current.log).on_value_change(
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "log", e.value
                                    )
                                )
                        ui.input("Chart title", value=chart.title).props(
                            "dense"
                        ).classes("w-full").on(
                            "blur",
                            lambda e: self._set_chart("title", e.sender.value or ""),
                        )
                        ui.number(
                            "Histogram bins",
                            value=chart.bins,
                            min=1,
                            max=500,
                            precision=0,
                        ).props("dense").classes("w-32").on_value_change(
                            lambda e: e.value and self._set_chart("bins", int(e.value))
                        )
            self._series_box = ui.column().classes("w-full gap-1")
        self._empty = ui.label("").classes("text-sm text-amber-700")
        self._notes = ui.column().classes("w-full gap-0")
        with ui.row().classes("gap-2"):
            ui.button(
                "Chart data (CSV)", icon="download", on_click=self._export_chart_data
            ).props("flat size=sm").tooltip("The points drawn, for the scope shown")
            ui.button("Image (SVG)", icon="image", on_click=self._export_svg).props(
                "flat size=sm"
            )
            ui.button("Image (PNG)", icon="image", on_click=self._export_png).props(
                "flat size=sm"
            )

    async def _set_chart(self, attribute: str, value: Any) -> None:
        if getattr(self.analysis.chart, attribute) != value:
            setattr(self.analysis.chart, attribute, value)
            await self._changed()

    async def _set_element(self, key: str, value: bool) -> None:
        setattr(self.analysis.chart.elements, key, bool(value))
        await self._changed()

    async def _set_axis(self, axis: str, attribute: str, value: Any) -> None:
        target = getattr(self.analysis.chart, axis)
        if getattr(target, attribute) != value:
            setattr(target, attribute, value if attribute == "log" else (value or ""))
            await self._changed()

    def _render_series(self) -> None:
        """The list of plotted series with their value field and settings."""
        fields = self._fields()
        self._series_box.clear()
        with self._series_box:
            for series in self.analysis.chart.series:
                with ui.row().classes("items-end gap-2 flex-wrap"):
                    ui.select(fields, value=self._name(series.y), label="Value").props(
                        "dense outlined"
                    ).classes("w-44").on_value_change(
                        lambda e, s=series: self._set_series_field(s, e.value)
                    )
                    ui.select(
                        _AGGREGATES, value=series.aggregate, label="Summarise"
                    ).props("dense outlined").classes("w-32").on_value_change(
                        lambda e, s=series: self._set_series(s, "aggregate", e.value)
                    )
                    ui.button(
                        "Series settings",
                        icon="settings",
                        on_click=lambda s=series: self._series_dialog(s),
                    ).props("flat size=sm")
                    ui.button(
                        icon="close", on_click=lambda s=series: self._remove_series(s)
                    ).props('flat dense size=sm aria-label="Remove series"').tooltip(
                        "Remove series"
                    )
            ui.button("Add series", icon="add", on_click=self._add_series).props(
                "flat size=sm"
            )

    async def _add_series(self) -> None:
        snapshot = self.session.snapshot
        fields = self._fields()
        if not fields:
            return
        used = {self._name(s.y) for s in self.analysis.chart.series}
        numeric = [
            name
            for name in fields
            if snapshot
            and any(
                isinstance(row.get(name), (int, float))
                or hasattr(row.get(name), "as_tuple")
                for row in snapshot.revision.rows[:200]
            )
        ]
        choice = next((n for n in numeric if n not in used), (numeric or fields)[0])
        self.analysis.chart.series.append(Series(y=self._ref(choice)))
        self._series_count = -1
        await self._changed()

    async def _remove_series(self, series: Series) -> None:
        self.analysis.chart.series.remove(series)
        self._series_count = -1
        await self._changed()

    async def _set_series_field(self, series: Series, name: str | None) -> None:
        ref = self._ref(name)
        if ref is not None and ref != series.y:
            series.y = ref
            await self._changed()

    async def _set_series(self, series: Series, attribute: str, value: Any) -> None:
        if getattr(series, attribute) != value:
            setattr(series, attribute, value)
            await self._changed()

    def _series_dialog(self, series: Series, pin_key: str | None = None) -> None:
        """Trend, uncertainty and labels of one series (also opened by clicking it)."""
        fields = self._fields()
        trend, unc, labels = series.trend, series.uncertainty, series.labels

        async def apply(target: Any, attribute: str, value: Any) -> None:
            if isinstance(value, str) and attribute in (
                "minus",
                "plus",
                "lower",
                "upper",
                "field",
            ):
                value = self._ref(value)
            if getattr(target, attribute) != value:
                setattr(target, attribute, value)
                await self._changed()

        def field_select(target: Any, attribute: str, label: str) -> None:
            ui.select(
                fields,
                value=self._name(getattr(target, attribute)),
                label=label,
                clearable=True,
            ).props("dense outlined").classes("w-40").on_value_change(
                lambda e: apply(target, attribute, e.value)
            )

        with ui.dialog() as dialog, ui.card().classes("w-[560px] max-w-full gap-2"):
            ui.label(f"Series “{series.name or self._name(series.y)}”").classes(
                "text-lg font-semibold"
            )
            ui.input("Legend name", value=series.name).props("dense").classes(
                "w-full"
            ).on("blur", lambda e: apply(series, "name", e.sender.value or ""))
            ui.label("Trend").classes("text-sm font-semibold")
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(_TRENDS, value=trend.kind, label="Type").props(
                    "dense outlined"
                ).classes("w-44").on_value_change(
                    lambda e: apply(trend, "kind", e.value)
                )
                ui.number("Polynomial degree", value=trend.degree, min=1, max=6).props(
                    "dense"
                ).classes("w-32").on_value_change(
                    lambda e: e.value and apply(trend, "degree", int(e.value))
                )
                ui.number(
                    "Period (observations)", value=trend.period, min=2, max=1000
                ).props("dense").classes("w-40").on_value_change(
                    lambda e: e.value and apply(trend, "period", int(e.value))
                )
                ui.switch("Equation", value=trend.show_equation).on_value_change(
                    lambda e: apply(trend, "show_equation", bool(e.value))
                )
                ui.switch("R²", value=trend.show_r2).on_value_change(
                    lambda e: apply(trend, "show_r2", bool(e.value))
                )
            ui.label("Uncertainty").classes("text-sm font-semibold")
            ui.label(
                "State what the interval means. Nothing is assumed: a value without "
                "an uncertainty is drawn without a bar."
            ).classes("text-xs text-gray-600")
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(_UNCERTAINTIES, value=unc.kind, label="Meaning").props(
                    "dense outlined"
                ).classes("w-72").on_value_change(lambda e: apply(unc, "kind", e.value))
                ui.number("Amount or %", value=unc.amount).props("dense").classes(
                    "w-28"
                ).on_value_change(lambda e: apply(unc, "amount", e.value))
                ui.number(
                    "Confidence level", value=unc.level, min=0.5, max=0.999, step=0.01
                ).props("dense").classes("w-32").on_value_change(
                    lambda e: e.value and apply(unc, "level", float(e.value))
                )
                ui.switch("Band on lines", value=unc.band).on_value_change(
                    lambda e: apply(unc, "band", bool(e.value))
                )
            with ui.row().classes("items-end gap-2 flex-wrap"):
                field_select(unc, "minus", "± / minus field")
                field_select(unc, "plus", "Plus field")
                field_select(unc, "lower", "Lower endpoint")
                field_select(unc, "upper", "Upper endpoint")
            ui.label("Data labels").classes("text-sm font-semibold")
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(_LABEL_MODES, value=labels.mode, label="Label").props(
                    "dense outlined"
                ).classes("w-44").on_value_change(
                    lambda e: apply(labels, "mode", e.value)
                )
                ui.select(_LABEL_CONTENT, value=labels.content, label="Shows").props(
                    "dense outlined"
                ).classes("w-48").on_value_change(
                    lambda e: apply(labels, "content", e.value)
                )
                field_select(labels, "field", "Field")
                ui.number("Decimals", value=labels.decimals, min=0, max=12).props(
                    "dense"
                ).classes("w-24").on_value_change(
                    lambda e: apply(
                        labels, "decimals", None if e.value is None else int(e.value)
                    )
                )
                ui.switch("Unit", value=labels.show_unit).on_value_change(
                    lambda e: apply(labels, "show_unit", bool(e.value))
                )
            pins = ui.column().classes("w-full gap-1")

            async def toggle_pin() -> None:
                existing = next((p for p in labels.pins if p.key == pin_key), None)
                if existing:
                    labels.pins.remove(existing)
                else:
                    labels.pins.append(LabelPin(key=pin_key))
                    labels.mode = "pinned" if labels.mode == "none" else labels.mode
                await self._changed()
                render_pins()

            def render_pins() -> None:
                pins.clear()
                with pins:
                    if pin_key is not None:
                        pinned = any(p.key == pin_key for p in labels.pins)
                        ui.button(
                            "Remove the label from this point"
                            if pinned
                            else "Keep a label on this point",
                            icon="push_pin",
                            on_click=toggle_pin,
                        ).props("outline size=sm")
                    stable = bool(
                        self.session.snapshot
                        and self.session.snapshot.revision.stable_keys
                    )
                    if labels.pins and not stable:
                        ui.label(
                            "This result has no unique key, so a pinned label is tied "
                            "to the group or series shown and may not survive a reload."
                        ).classes("text-xs text-amber-700")
                    for pin in labels.pins:
                        with ui.row().classes("items-center gap-2"):
                            ui.label(f"Pinned {pin.key}").classes("text-sm")
                            for axis in ("dx", "dy"):
                                ui.number(
                                    f"Move {axis[1].upper()} (px)",
                                    value=getattr(pin, axis),
                                ).props("dense").classes("w-28").on_value_change(
                                    lambda e, pin=pin, axis=axis: apply(
                                        pin, axis, float(e.value or 0)
                                    )
                                )

            render_pins()
            with ui.row().classes("w-full justify-end"):
                ui.button("Close", on_click=dialog.close).props("flat")
        dialog.open()

    def _on_chart_click(self, event) -> None:
        """Inspect the snapshot that supplied the mounted chart."""
        from dbvisual.app.components.chart_details import chart_click

        data = getattr(event, "data", {})
        generation = data.get("dbvGeneration") if isinstance(data, dict) else None
        snapshot = (
            self._display_history.get(generation)
            if generation is not None
            else self._displayed
        )
        if snapshot is None:
            return
        chart_click(
            event,
            snapshot.plot,
            snapshot.revision,
            snapshot.analysis,
            locate=getattr(self.session.source, "locate", None),
            on_settings=lambda index: self._point_settings(snapshot, index),
        )

    def _point_settings(self, snapshot, index):
        series_id = snapshot.plot.lineage[index]["series_id"].split(":")[0]
        series = next(
            (s for s in self.analysis.chart.series if s.id == series_id), None
        )
        if series:
            self._series_dialog(series, pin_key=snapshot.plot.table[index].get("key"))

    def _show_chart_data(self):
        from dbvisual.app.components.chart_details import show_data

        snapshot = self._displayed
        if snapshot:
            show_data(
                snapshot.plot,
                snapshot.revision,
                snapshot.analysis,
                locate=getattr(self.session.source, "locate", None),
            )

    async def _export_rows(self, fmt: str) -> None:
        """Export the rows of the revision on screen, frozen at this moment."""
        frozen = freeze(self.session)
        if frozen is None:
            ui.notify("There is no result to export yet.", type="warning")
            return
        name = "".join(c if c.isalnum() or c in "-_" else "_" for c in frozen.title)
        if fmt == "csv":
            ui.download(rows_csv(frozen).encode("utf-8-sig"), f"{name}.csv")
        elif fmt == "tsv":
            await ui.clipboard.write(rows_tsv(frozen))
        else:
            writer = write_html if fmt == "html" else write_xlsx
            # Written in a worker thread: a large file must not stop the panel,
            # and whatever changes meanwhile cannot reach the frozen copy.
            path = await run.io_bound(writer, frozen)
            if path is None:
                return  # the application is closing
            ui.download(str(path))
        done = "Copied" if fmt == "tsv" else "Exported"
        ui.notify(f"{done}: {frozen.summary}", type="positive")

    async def _export_chart_data(self) -> None:
        snapshot = self.session.snapshot
        if snapshot is None or not snapshot.plot.table:
            ui.notify("There is no chart data to export.", type="warning")
            return
        columns = list(dict.fromkeys(k for row in snapshot.plot.table for k in row))
        text = spreadsheet_csv(columns, columns, snapshot.plot.table)
        ui.download(text.encode("utf-8-sig"), "chart-data.csv")
        ui.notify(f"Exported: {snapshot.revision.describe()}", type="positive")

    async def _export_png(self) -> None:
        await self._export_image("png")

    async def _export_svg(self) -> None:
        await self._export_image("svg")

    async def _export_image(self, fmt):
        """Freeze plotted values and their explanatory context before awaiting."""
        from copy import deepcopy
        import textwrap

        snapshot = self._displayed
        if snapshot is None or not snapshot.plot.option:
            ui.notify("There is no chart to export.", type="warning")
            return
        option = deepcopy(snapshot.plot.option)
        lines = [textwrap.fill(line, 100) for line in snapshot.plot.context]
        caption = "\n".join(lines)
        caption_height = 18 * (caption.count("\n") + 1) + 30
        option["graphic"] = [
            {
                "type": "text",
                "left": 20,
                "bottom": 10,
                "style": {
                    "text": caption,
                    "fontSize": 12,
                    "fill": "#334155",
                    "lineHeight": 18,
                },
            }
        ]
        option["backgroundColor"] = "#ffffff"
        option.setdefault("grid", {})["bottom"] = caption_height + 60
        if snapshot.analysis.chart.type == "pie":
            for series in option.get("series", []):
                series["center"] = ["50%", 210]
                series["radius"] = 150
            option["legend"] = {**option.get("legend", {}), "top": 420}
        with ui.element("div").style(
            "position:fixed;left:-10000px;top:0;width:900px"
        ) as box:
            vector = (
                ui.echart(option, renderer="svg" if fmt == "svg" else "canvas")
                .classes("dbv-export-chart")
                .style(f"width:900px;height:{480 + caption_height}px")
            )
        try:
            await ui.context.client.connected()
            await ui.run_javascript("new Promise(r => setTimeout(r, 600))", timeout=5)
            data = await vector.run_chart_method(
                "getDataURL", {"type": fmt, "pixelRatio": 2}
            )
            ui.download(_decode_data_url(data), f"chart.{fmt}")
        finally:
            box.delete()

    # -- statistics -----------------------------------------------------------

    def _build_statistics_tab(self) -> None:
        stats = self.analysis.statistics
        with ui.row().classes("w-full items-end gap-2 flex-wrap"):
            self._stat_fields = (
                ui.select([], label="Fields (empty = all numeric)", multiple=True)
                .props("dense outlined use-chips")
                .classes("w-72")
            )
            self._stat_fields.on_value_change(
                lambda e: self._set_stats(
                    "fields", [self._ref(n) for n in e.value or []]
                )
            )
            self._stat_groups = (
                ui.select([], label="Per group of", multiple=True)
                .props("dense outlined use-chips")
                .classes("w-64")
            )
            self._stat_groups.on_value_change(
                lambda e: self._set_stats(
                    "group_by", [self._ref(n) for n in e.value or []]
                )
            )
            self._percentiles = (
                ui.input(
                    "Percentiles (%)",
                    value=", ".join(f"{p * 100:g}" for p in stats.percentiles),
                )
                .props("dense outlined")
                .classes("w-40")
                .tooltip("Interpolated at position (n − 1)·p of the sorted values")
            )
            self._percentiles.on("blur", self._set_percentiles)
        self._stats_box = ui.column().classes("w-full gap-3 overflow-auto")

    async def _set_stats(self, attribute: str, refs: list[FieldRef | None]) -> None:
        value = [r for r in refs if r is not None]
        if getattr(self.analysis.statistics, attribute) != value:
            setattr(self.analysis.statistics, attribute, value)
            await self._changed()

    async def _set_percentiles(self) -> None:
        try:
            values = [
                float(part) / 100
                for part in (self._percentiles.value or "").replace(";", ",").split(",")
                if part.strip()
            ]
            if any(not 0 <= v <= 1 for v in values):
                raise ValueError
        except ValueError:
            ui.notify(
                "Enter percentiles between 0 and 100, e.g. 25, 75.", type="warning"
            )
            return
        if values != self.analysis.statistics.percentiles:
            self.analysis.statistics.percentiles = values
            await self._changed()

    def _render_statistics(self) -> None:
        snapshot = self.session.snapshot
        self._stats_box.clear()
        if snapshot is None:
            return
        percentiles = self.analysis.statistics.percentiles
        headers = [
            "Field", "Unit", "Rows", "Valid", "Missing", "Invalid", "Sum", "Min",
            "Max", "Mean", "Median", "Sample SD",
            *(f"P{p * 100:g}" for p in percentiles), "Note",
        ]  # fmt: skip
        with self._stats_box:
            ui.label(snapshot.revision.describe()).classes("text-sm text-gray-600")
            for group in snapshot.statistics:
                ui.label(f"{group.caption} · {group.rows:,} rows").classes(
                    "text-sm font-semibold"
                )
                rows = [
                    [
                        s.field,
                        s.unit,
                        f"{s.rows:,}",
                        f"{s.valid:,}",
                        f"{s.missing:,}",
                        f"{s.invalid:,}",
                        display(s.sum),
                        display(s.min),
                        display(s.max),
                        display(s.mean),
                        display(s.median),
                        display(s.sd),
                        *(display(s.percentiles.get(p)) for p in percentiles),
                        s.note,
                    ]  # fmt: skip
                    for s in group.summaries
                ]
                columns = [
                    {
                        "name": f"c{i}",
                        "label": h,
                        "field": f"c{i}",
                        "align": "left" if i < 2 else "right",
                    }
                    for i, h in enumerate(headers)
                ]
                ui.table(
                    columns=columns,
                    rows=[{f"c{i}": v for i, v in enumerate(r)} for r in rows],
                ).props("dense flat bordered").classes("w-full")

    # -- formulas -------------------------------------------------------------

    def _build_formula_tab(self) -> None:
        ui.label(
            "A calculated column is an expression over the fields of a row. It can be "
            "filtered, charted and exported; it is never written to the database."
        ).classes("text-sm text-gray-600")
        self._formula_box = ui.column().classes("w-full gap-1")
        ui.button(
            "Add calculated column",
            icon="add",
            on_click=lambda: self._formula_dialog(None),
        ).props("outline size=sm")
        ui.separator()
        ui.label("Vary an input").classes("text-sm font-semibold")
        ui.label(
            "Recomputes one calculated column while a single numeric input changes; "
            "the other inputs keep the values of the baseline row. This is a "
            "deterministic sensitivity, not a statistical interval."
        ).classes("text-xs text-gray-600")
        self._sensitivity_controls = ui.row().classes(
            "w-full items-end gap-2 flex-wrap"
        )
        self._sensitivity_box = ui.column().classes("w-full")

    def _render_formulas(self) -> None:
        snapshot = self.session.snapshot
        self._formula_box.clear()
        with self._formula_box:
            if not self.analysis.formulas:
                ui.label("No calculated columns yet.").classes("text-sm text-gray-500")
            for formula in self.analysis.formulas:
                with ui.row().classes("items-center gap-2 flex-wrap"):
                    unit = f" [{formula.unit}]" if formula.unit else ""
                    ui.label(f"{formula.name}{unit} = {formula.expression}").classes(
                        "text-sm font-mono"
                    )
                    if snapshot:
                        broken = snapshot.revision.broken.get(formula.name)
                        invalid = snapshot.revision.invalid.get(formula.name, {})
                        if broken:
                            ui.label(broken).classes("text-xs text-red-700")
                        elif invalid:
                            index, reason = next(iter(invalid.items()))
                            ui.label(
                                f"{len(invalid)} invalid row(s); row {index + 1}: {reason}"
                            ).classes("text-xs text-amber-700")
                    ui.button(
                        icon="edit", on_click=lambda f=formula: self._formula_dialog(f)
                    ).props(f'flat dense size=sm aria-label="Edit {formula.name}"')
                    ui.button(
                        icon="delete",
                        on_click=lambda f=formula: self._remove_formula(f),
                    ).props(
                        f'flat dense size=sm color=negative aria-label="Remove {formula.name}"'
                    )
        self._render_sensitivity_controls()

    async def _remove_formula(self, formula: FormulaField) -> None:
        self.analysis.formulas.remove(formula)
        if (
            self.analysis.sensitivity
            and self.analysis.sensitivity.formula_id == formula.id
        ):
            self.analysis.sensitivity = None
        await self._changed()

    def _formula_dialog(self, existing: FormulaField | None) -> None:
        committed = self.session.committed
        source_fields = list(committed.fields) if committed else []
        identifiers = identifier_map(source_fields)
        others = [f for f in self.analysis.formulas if f is not existing]
        snapshot = self.session.snapshot
        selected = self.session.source.view_state().selected_keys
        indexes = (
            sorted(
                range(snapshot.revision.count),
                key=lambda i: snapshot.revision.keys[i] not in selected,
            )
            if snapshot
            else []
        )
        sample = (
            [dict(snapshot.revision.rows[i]) for i in indexes[:10]] if snapshot else []
        )
        with ui.dialog() as dialog, ui.card().classes("w-[620px] max-w-full gap-2"):
            ui.label(
                "Edit calculated column" if existing else "Add calculated column"
            ).classes("text-lg font-semibold")
            with ui.row().classes("w-full gap-2"):
                name = ui.input(
                    "Name", value=existing.name if existing else ""
                ).classes("grow")
                unit = ui.input(
                    "Unit (optional)", value=existing.unit if existing else ""
                ).classes("w-32")
            expression = (
                ui.textarea("Expression", value=existing.expression if existing else "")
                .props("outlined autogrow input-class=font-mono spellcheck=false")
                .classes("w-full")
            )
            choices = {
                ident: (ident if ident == field else f"{ident}  ({field})")
                for ident, field in identifiers.items()
            }
            choices |= {f.name: f"{f.name}  (calculated)" for f in others}
            picker = (
                ui.select(choices, label="Insert a field", with_input=True)
                .props("dense outlined")
                .classes("w-full")
            )

            def insert(event) -> None:
                if event.value:
                    expression.value = f"{expression.value or ''}{event.value}"
                    picker.value = None

            picker.on_value_change(insert)
            ui.label(
                "Operators + - * / // % **, comparisons, a if test else b. Functions: "
                + ", ".join(function_names())
                + ". An empty input gives an empty result."
            ).classes("text-xs text-gray-600")
            result = ui.label("").props('role="status"').classes("text-sm")
            preview_box = ui.column().classes("w-full")

            def show_preview() -> None:
                values, problem = preview(
                    expression.value or "",
                    sample,
                    others,
                    source_fields,
                    name=(name.value or "").strip() or "_preview",
                )
                result.set_text(
                    problem
                    or (
                        "Analysis formula preview · unsaved data"
                        if snapshot and snapshot.revision.preview
                        else "Analysis formula preview"
                    )
                )
                import ast

                try:
                    names = {
                        node.id
                        for node in ast.walk(ast.parse(expression.value or ""))
                        if isinstance(node, ast.Name)
                    }
                except SyntaxError:
                    names = set()
                inputs = [
                    field for ident, field in identifiers.items() if ident in names
                ]
                from dbvisual.app.components.chart_details import data_table

                rows = []
                for position, row in enumerate(sample):
                    value, error = preview(
                        expression.value or "",
                        [row],
                        others,
                        source_fields,
                        name=(name.value or "").strip() or "_preview",
                    )
                    v = value[0] if value else None
                    unit_text = unit.value or ""
                    shown_value = (
                        (f"{v:.6g}" if isinstance(v, float) else str(v))
                        if v is not None
                        else "—"
                    )
                    rows.append(
                        {
                            "Record": snapshot.revision.keys[indexes[position]]
                            or f"Row {indexes[position] + 1}",
                            **{field: row.get(field) for field in inputs},
                            "Result": shown_value + unit_text,
                            "Reason": error or ("Missing input" if v is None else ""),
                        }
                    )
                preview_box.clear()
                with preview_box:
                    data_table(rows)

            expression.on_value_change(lambda _e: show_preview())
            unit.on_value_change(lambda _e: show_preview())
            show_preview()

            async def save() -> None:
                label = (name.value or "").strip()
                if not label.isidentifier():
                    ui.notify(
                        "Use letters, digits and _ for the name (it is used in formulas).",
                        type="warning",
                    )
                    return
                if label in source_fields or any(f.name == label for f in others):
                    ui.notify(
                        "That name is already used by another field.", type="warning"
                    )
                    return
                _values, problem = preview(
                    expression.value or "", [], others, source_fields, name=label
                )
                if problem and "Row " not in problem:
                    ui.notify(problem, type="warning")
                    return
                if existing:
                    existing.name, existing.unit = label, (unit.value or "").strip()
                    existing.expression = expression.value.strip()
                else:
                    self.analysis.formulas.append(
                        FormulaField(
                            name=label,
                            expression=expression.value.strip(),
                            unit=(unit.value or "").strip(),
                        )
                    )
                dialog.close()
                await self._changed()

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button("Cancel", on_click=dialog.close).props("flat")
                ui.button("Save column", on_click=save).props("color=primary")
        dialog.open()

    def _render_sensitivity_controls(self) -> None:
        formulas = {f.id: f.name for f in self.analysis.formulas}
        current = self.analysis.sensitivity
        self._sensitivity_controls.clear()
        with self._sensitivity_controls:
            if not formulas:
                ui.label("Add a calculated column first.").classes(
                    "text-sm text-gray-500"
                )
                return
            committed = self.session.committed
            inputs = list(committed.fields) if committed else []
            target = (
                ui.select(
                    formulas,
                    value=current.formula_id if current else None,
                    label="Output",
                )
                .props("dense outlined")
                .classes("w-44")
            )
            varied = (
                ui.select(
                    inputs,
                    value=self._name(current.input) if current else None,
                    label="Input to vary",
                )
                .props("dense outlined")
                .classes("w-44")
            )
            low = (
                ui.number("From", value=current.lower if current else None)
                .props("dense")
                .classes("w-24")
            )
            high = (
                ui.number("To", value=current.upper if current else None)
                .props("dense")
                .classes("w-24")
            )
            count = (
                ui.number(
                    "Points", value=current.points if current else 11, min=2, max=1001
                )
                .props("dense")
                .classes("w-24")
            )

            async def apply() -> None:
                if (
                    not (target.value and varied.value)
                    or low.value is None
                    or high.value is None
                ):
                    ui.notify(
                        "Choose the output, the input and its bounds.", type="warning"
                    )
                    return
                if not low.value < high.value:
                    ui.notify("“From” must be below “To”.", type="warning")
                    return
                self.analysis.sensitivity = Sensitivity(
                    formula_id=target.value,
                    input=FieldRef.source(varied.value),
                    lower=float(low.value),
                    upper=float(high.value),
                    points=int(count.value or 11),
                )
                await self._changed()

            async def clear() -> None:
                self.analysis.sensitivity = None
                await self._changed()

            ui.button("Show", on_click=apply).props("outline size=sm")
            ui.button("Clear", on_click=clear).props("flat size=sm")

    def _render_sensitivity(self) -> None:
        self._sensitivity_box.clear()
        settings, snapshot = self.analysis.sensitivity, self.session.snapshot
        committed = self.session.committed
        if settings is None or snapshot is None or committed is None:
            return
        formula = self.analysis.formula_by_id(settings.formula_id)
        if formula is None or not snapshot.revision.rows:
            return
        rows, keys = snapshot.revision.rows, snapshot.revision.keys
        index = (
            keys.index(settings.baseline_key) if settings.baseline_key in keys else 0
        )
        baseline = dict(rows[index])
        varied = settings.input.ref

        def output(x: float) -> float | None:
            computed = compute(
                [{**baseline, varied: x}],
                self.analysis.formulas,
                list(committed.fields),
            )
            reason = computed.invalid.get(formula.name, {}).get(0)
            if reason:
                raise ValueError(reason)
            return computed.rows[0].get(formula.name)

        points = sensitivity(output, settings.lower, settings.upper, settings.points)
        valid = [[x, y] for x, y, _reason in points if y is not None]
        invalid = [(x, reason) for x, y, reason in points if y is None]
        unit_in = snapshot.revision.units.get(varied, "")
        unit_out = formula.unit
        with self._sensitivity_box:
            ui.label(
                f"{formula.name} against {varied}; other inputs from the baseline row "
                f"{keys[index] or index + 1} ({varied} = {baseline.get(varied)})."
            ).classes("text-sm")
            ui.echart(
                {
                    "tooltip": {"trigger": "axis"},
                    "grid": {"left": 70, "right": 30, "top": 30, "bottom": 50},
                    "xAxis": {
                        "type": "value",
                        "scale": True,
                        "name": f"{varied}{f' ({unit_in})' if unit_in else ''}",
                        "nameLocation": "middle",
                        "nameGap": 28,
                    },
                    "yAxis": {
                        "type": "value",
                        "scale": True,
                        "name": f"{formula.name}{f' ({unit_out})' if unit_out else ''}",
                    },
                    "series": [{"type": "line", "data": valid, "showSymbol": True}],
                }
            ).classes("w-full h-[300px]")
            if invalid:
                x, reason = invalid[0]
                ui.label(
                    f"{len(invalid)} point(s) could not be computed and are not drawn "
                    f"(at {varied} = {x:g}: {reason})"
                ).classes("text-xs text-amber-700")

    # -- updates --------------------------------------------------------------

    def _on_revision(self, session: AnalysisSession) -> None:
        """Called by the session after every new revision, from any client."""
        if self.root.is_deleted:
            return
        with self.root:
            self._render(session)

    def _render(self, session: AnalysisSession) -> None:
        snapshot = session.snapshot
        self._busy.set_visibility(session.loading)
        self._stale.set_visibility(bool(session.stale_reason))
        self._stale.tooltip(session.stale_reason or "")
        if session.ended:
            self._status.set_text(
                f"The live link ended: {session.stale_reason} Reopen the saved analysis "
                "from its sheet or report."
            )
            self._status.classes(replace="text-sm text-red-700")
            self._preview.set_visibility(False)
            return
        if snapshot is None:
            self._status.set_text(session.stale_reason or "Loading…")
            self._preview.set_visibility(False)
            return
        revision, plot = snapshot.revision, snapshot.plot
        self._displayed = snapshot
        self._chart_summary.set_text(
            " · ".join(
                line
                for line in plot.context
                if line.startswith(
                    ("Source =", "Category / X =", "Parameters:", "100% =")
                )
                or ": Value =" in line
                or "rows contribute" in line
            )
        )
        self._display_history[snapshot.revision.generation] = snapshot
        if len(self._display_history) > 2:
            del self._display_history[next(iter(self._display_history))]
        self._chart_context.clear()
        with self._chart_context:
            for line in plot.context:
                ui.label(line).classes("text-xs")
        self._status.set_text(revision.describe())
        self._status.classes(
            replace="text-sm "
            + ("text-red-700" if session.stale_reason else "text-gray-700")
        )
        if session.stale_reason:
            self._status.set_text(f"{revision.describe()} — {session.stale_reason}")
        self._preview.set_visibility(revision.preview)
        self._export_scope.set_text(scope_summary(revision))
        self._scope_note.set_text(
            "This result has no unique key, so its selected rows cannot be told "
            "apart. Include the primary key of the main table in the query, or "
            "analyse all filtered rows."
            if revision.scope == "selected" and not revision.stable_keys
            else ""
        )
        if session.last_refresh:
            self._refreshed.set_text(f"Reread at {session.last_refresh:%H:%M:%S}")
        if self._name_input.value != self.analysis.name:
            self._name_input.value = self.analysis.name
        if self._scope.value != self.analysis.scope:
            self._scope.value = self.analysis.scope

        fields = list(revision.fields)
        chart = self.analysis.chart
        for select, ref in ((self._x, chart.x), (self._split, chart.split_by)):
            if select.options != fields or select.value != self._name(ref):
                select.set_options(fields, value=self._name(ref))
        if self._type.value != chart.type:
            self._type.value = chart.type
        choices = dict(plot.pie_choices)
        self._pie.set_visibility(chart.type == "pie" and len(choices) > 1)
        if choices and self._pie.options != choices:
            self._pie.set_options(
                choices, value=chart.pie_series or next(iter(choices))
            )
        signature = (len(chart.series), tuple(fields))
        if signature != self._series_count:
            self._series_count = signature
            self._render_series()

        self._empty.set_text(plot.empty_reason)
        if plot.option and not plot.empty_reason:
            if self._chart is None or self._chart.is_deleted:
                self._chart_box.clear()
                with self._chart_box:
                    self._chart = ui.echart(
                        plot.option, on_point_click=self._on_chart_click
                    ).classes("w-full h-[420px]")
            else:
                # Same element, new option: zoom and focus are kept.
                self._chart.options.clear()
                self._chart.options.update(plot.option)
                self._chart.update()
        elif self._chart is not None:
            self._chart_box.clear()
            self._chart = None
        self._notes.clear()
        with self._notes:
            for note in dict.fromkeys(plot.notes):
                ui.label(note).classes("text-xs text-gray-600")

        stat_fields = [self._name(r) for r in self.analysis.statistics.fields]
        stat_groups = [self._name(r) for r in self.analysis.statistics.group_by]
        for select, value in (
            (self._stat_fields, stat_fields),
            (self._stat_groups, stat_groups),
        ):
            wanted = [v for v in value if v in fields]
            if select.options != fields or (select.value or []) != wanted:
                select.set_options(fields, value=wanted)
        self._render_statistics()
        self._render_formulas()
        self._render_sensitivity()


def _decode_data_url(data: str) -> bytes:
    """Bytes of a ``data:`` URL returned by the chart (base64 or URL-encoded)."""
    import base64
    from urllib.parse import unquote_to_bytes

    header, _, payload = data.partition(",")
    return (
        base64.b64decode(payload) if ";base64" in header else unquote_to_bytes(payload)
    )
