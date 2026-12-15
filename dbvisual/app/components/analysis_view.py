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

from dbvisual.i18n import t as tr
from dbvisual.i18n import join_text, render_value, source_text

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
    "all": tr("help.534f71f234de"),
    "page": tr("help.af778b34c402"),
    "selected": tr("help.c0ae28393604"),
}
_TYPES = {
    "column": tr("grid.columns"),
    "bar": tr("analysis_view.77a97ac18c74"),
    "line": tr("analysis_view.d7956ea6626c"),
    "scatter": tr("analysis_view.1a98c3ae7b69"),
    "histogram": tr("analysis_view.f16459104f92"),
    "pie": tr("analysis_view.9318d4f63aef"),
}
_AGGREGATES = {
    "none": tr("analysis_view.64ba22c9cb51"),
    "sum": tr("form_layout.sum_fc9ce1"),
    "mean": tr("analysis_view.51cda54aed23"),
    "median": tr("analysis_view.b887ba2a5f48"),
    "min": tr("form_layout.minimum_5d398e"),
    "max": tr("form_layout.maximum_a8df2f"),
    "count": tr("form_layout.count_66e129"),
}
_TRENDS = {
    "none": tr("analysis_view.6eef6648406c"),
    "linear": tr("analysis_view.af502f2b37ee"),
    "logarithmic": tr("analysis_view.65fa51781bbb"),
    "exponential": tr("analysis_view.34533450ac1f"),
    "power": tr("analysis_view.7548ab52c3d1"),
    "polynomial": tr("analysis_view.61b50dc48288"),
    "moving_average": tr("analysis_view.b708a10dd5c1"),
}
_UNCERTAINTIES = {"none": tr("analysis_view.6eef6648406c"), **METHOD_LABELS}
_LABEL_MODES = {
    "none": tr("analysis_view.6eef6648406c"),
    "all": tr("analysis_view.d2434690eefa"),
    "last": tr("analysis_view.a67437e52dfa"),
    "extrema": tr("analysis_view.ad39b9515886"),
    "pinned": tr("analysis_view.ba4513f956ab"),
}
_LABEL_CONTENT = {
    "value": tr("analysis_view.value_8dce17"),
    "category": tr("analysis_view.a3c686e711e4"),
    "percent": tr("analysis_view.244889dc5e01"),
    "category_value_percent": tr("analysis_view.dbcf4305c9bf"),
    "field": tr("analysis_view.b5a4ade3c91a"),
}
_ELEMENTS = {
    "title": tr("analysis_view.chart_title_eb16e0"),
    "legend": tr("analysis_view.5846955db6be"),
    "gridlines": tr("analysis_view.2ba2d05a78e7"),
    "labels": tr("analysis_view.data_labels_325506"),
    "trend": tr("analysis_view.b04e530b54f2"),
    "error_bars": tr("analysis_view.aaf9e163903b"),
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
            with ui.expansion(
                tr("analysis_view.analysis_settings_27c338"), icon="settings"
            ).classes("w-full") as self._analysis_settings:
                with ui.row().classes("w-full items-center gap-2 flex-wrap"):
                    self._name_input = (
                        ui.input(
                            tr("analysis_host.analysis_62c7fc"),
                            value=self.analysis.name,
                        )
                        .props("dense outlined")
                        .classes("w-56")
                    )
                    self._name_input.on("blur", self._rename)
                    self._scope = (
                        ui.select(
                            _SCOPES,
                            value=self.analysis.scope,
                            label=tr("analysis_view.rows_analysed_b16203"),
                        )
                        .props("dense outlined")
                        .classes("w-48")
                    )
                    self._scope.on_value_change(self._set_scope)
                    self._interval = (
                        ui.number(
                            tr("analysis_view.reread_every_s_e22a42"),
                            value=self.analysis.refresh_seconds,
                            min=0,
                            max=3600,
                            precision=0,
                        )
                        .props("dense outlined")
                        .classes("w-36")
                        .tooltip(
                            tr(
                                "analysis_view.how_often_changes_made_elsewhere_are_looked_e84023"
                            )
                        )
                    )
                    self._interval.on_value_change(self._set_interval)
                    if self._on_save is not None:
                        ui.button(
                            tr("analysis_view.save_analysis_7f7bed"),
                            icon="save",
                            on_click=self._save,
                        ).props("outline size=sm")
                    with ui.dropdown_button(
                        tr("help.4a54df8f6d16"), icon="download"
                    ).props("outline size=sm auto-close"):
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
                            tr("analysis_view.open_in_another_window_64a95e"),
                            icon="open_in_new",
                            on_click=self._on_open_window,
                        ).props("outline size=sm")
                    if self._on_open_notebook is not None:
                        ui.button(
                            tr("analysis_host.open_in_notebook_2d050a"),
                            icon="terminal",
                            on_click=self._on_open_notebook,
                        ).props("outline size=sm").tooltip(
                            tr(
                                "analysis_view.read_these_rows_from_a_python_notebook_b7abe5"
                            )
                        )
                    if self._on_close is not None:
                        ui.button(
                            tr("analysis_view.back_to_data_23fd3b"),
                            icon="arrow_back",
                            on_click=self._on_close,
                        ).props("flat size=sm")
            with ui.row().classes("w-full items-center gap-2"):
                self._status = ui.label("").props('role="status"').classes("text-sm")
                self._preview = ui.badge(
                    tr("designer.preview"), color="orange"
                ).tooltip(
                    tr("analysis_view.includes_edits_that_are_not_saved_yet_ac56a5")
                )
                self._stale = ui.badge(tr("help.189cc40c2206"), color="red")
                self._busy = ui.spinner(size="xs")
                self._refreshed = ui.label("").classes(
                    "text-xs text-gray-500 hidden lg:block"
                )
            # Why a scope cannot be used with this result (LA-02).
            self._scope_note = ui.label("").classes("text-xs text-amber-700")
            with ui.tabs().classes("w-full") as tabs:
                charts = ui.tab(
                    "Charts", label=tr("analysis_view.charts_8610e3"), icon="insights"
                )
                statistics = ui.tab(
                    "Statistics",
                    label=tr("analysis_view.statistics_2086b2"),
                    icon="functions",
                )
                formulas = ui.tab(
                    "Formulas",
                    label=tr("analysis_view.formulas_23837e"),
                    icon="calculate",
                )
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
        if event.value is not None:
            self.session.set_refresh_interval(max(0, int(event.value)))

    def _save(self) -> None:
        problem = self._on_save() if self._on_save else None
        if problem:
            ui.notify(problem, type="negative", multi_line=True)
        else:
            self.session.dirty = False
            ui.notify(
                tr(
                    "analysis_view.analysis_self_analysis_name_saved_6af956",
                    self_analysis_name=self.analysis.name,
                ),
                type="positive",
            )

    # -- charts ---------------------------------------------------------------

    def _build_chart_tab(self) -> None:
        self._chart_summary = ui.label("").classes("text-xs max-h-20 overflow-auto")
        self._chart_box = ui.column().classes("w-full")
        ui.button(
            tr("analysis_view.show_chart_data_b2ee09"),
            icon="table_chart",
            on_click=self._show_chart_data,
        ).props("outline size=sm")
        with ui.expansion(
            tr("analysis_view.chart_context_3ca71a"), icon="info"
        ).classes("w-full"):
            self._chart_context = ui.column().classes("w-full gap-0")
        with ui.expansion(
            tr("analysis_view.chart_settings_ae445d"), icon="settings"
        ).classes("w-full"):
            chart = self.analysis.chart
            with ui.row().classes("w-full items-end gap-2 flex-wrap"):
                self._type = (
                    ui.select(
                        _TYPES,
                        value=chart.type,
                        label=tr("analysis_view.chart_type_25590b"),
                    )
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._type.on_value_change(lambda e: self._set_chart("type", e.value))
                self._x = (
                    ui.select(
                        {},
                        label=tr("analysis_view.x_axis_category_4434e4"),
                        clearable=True,
                    )
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._x.on_value_change(
                    lambda e: self._set_chart("x", self._ref(e.value))
                )
                self._x_label = (
                    ui.select({}, label=tr("workspace.group_label"), clearable=True)
                    .props("dense outlined")
                    .classes("w-40")
                )
                self._x_label.on_value_change(
                    lambda e: self._set_chart("x_label", self._ref(e.value))
                )
                self._x_keys = (
                    ui.select({}, label=tr("workspace.group_keys"), multiple=True)
                    .props("dense outlined use-chips")
                    .classes("w-44")
                )
                self._x_keys.on_value_change(
                    lambda e: self._set_chart(
                        "x_keys", [self._ref(k) for k in e.value or []]
                    )
                )
                self._split = (
                    ui.select(
                        {},
                        label=tr("analysis_view.split_into_series_by_267ba0"),
                        clearable=True,
                    )
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._split.on_value_change(
                    lambda e: self._set_chart("split_by", self._ref(e.value))
                )
                self._pie = (
                    ui.select({}, label=tr("analysis_view.pie_shows_45eabd"))
                    .props("dense outlined")
                    .classes("w-44")
                )
                self._pie.on_value_change(
                    lambda e: self._set_chart("pie_series", e.value)
                )
                with ui.button(
                    tr("analysis_view.chart_elements_6d5ffc"), icon="tune"
                ).props("outline size=sm"):
                    with (
                        ui.menu().props("auto-close=false"),
                        ui.column().classes("p-3 gap-1"),
                    ):
                        ui.label(tr("analysis_view.show_d97d1e")).classes(
                            "text-sm font-semibold"
                        )
                        for key, label in _ELEMENTS.items():
                            ui.switch(
                                label, value=getattr(chart.elements, key)
                            ).on_value_change(
                                lambda e, key=key: self._set_element(key, e.value)
                            )
                        ui.separator()
                        ui.label(tr("analysis_view.axes_d75f36")).classes(
                            "text-sm font-semibold"
                        )
                        for axis, caption in (("x_axis", "X"), ("y_axis", "Y")):
                            current = getattr(chart, axis)
                            with ui.row().classes("items-center gap-2"):
                                ui.input(
                                    tr(
                                        "analysis_view.caption_title_9d905b",
                                        caption=caption,
                                    ),
                                    value=current.title,
                                ).props("dense").classes("w-32").on(
                                    "blur",
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "title", e.sender.value
                                    ),
                                )
                                ui.input(
                                    tr(
                                        "analysis_view.caption_unit_4093cc",
                                        caption=caption,
                                    ),
                                    value=current.unit,
                                ).props("dense").classes("w-20").on(
                                    "blur",
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "unit", e.sender.value
                                    ),
                                )
                                ui.switch(
                                    tr("analysis_view.log_8bf95e"), value=current.log
                                ).on_value_change(
                                    lambda e, axis=axis: self._set_axis(
                                        axis, "log", e.value
                                    )
                                )
                        ui.input(
                            tr("analysis_view.chart_title_eb16e0"), value=chart.title
                        ).props("dense").classes("w-full").on(
                            "blur",
                            lambda e: self._set_chart("title", e.sender.value or ""),
                        )
                        ui.number(
                            tr("analysis_view.histogram_bins_032802"),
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
                tr("analysis_view.chart_data_csv_8bc674"),
                icon="download",
                on_click=self._export_chart_data,
            ).props("flat size=sm").tooltip(
                tr("analysis_view.the_points_drawn_for_the_scope_shown_f4a15a")
            )
            ui.button(
                tr("analysis_view.image_svg_78dc10"),
                icon="image",
                on_click=self._export_svg,
            ).props("flat size=sm")
            ui.button(
                tr("analysis_view.image_png_fbdecf"),
                icon="image",
                on_click=self._export_png,
            ).props("flat size=sm")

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
                    ui.select(
                        fields,
                        value=self._name(series.y),
                        label=tr("analysis_view.value_8dce17"),
                    ).props("dense outlined").classes("w-44").on_value_change(
                        lambda e, s=series: self._set_series_field(s, e.value)
                    )
                    ui.select(
                        _AGGREGATES,
                        value=series.aggregate,
                        label=tr("analysis_view.summarise_03bf67"),
                    ).props("dense outlined").classes("w-32").on_value_change(
                        lambda e, s=series: self._set_series(s, "aggregate", e.value)
                    )
                    ui.button(
                        tr("analysis_view.series_settings_758634"),
                        icon="settings",
                        on_click=lambda s=series: self._series_dialog(s),
                    ).props("flat size=sm")
                    ui.button(
                        icon="close", on_click=lambda s=series: self._remove_series(s)
                    ).props('flat dense size=sm aria-label="Remove series"').tooltip(
                        tr("analysis_view.remove_series_345ae1")
                    )
            ui.button(
                tr("analysis_view.add_series_ddde1c"),
                icon="add",
                on_click=self._add_series,
            ).props("flat size=sm")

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
                label=source_text(label),
                clearable=True,
            ).props("dense outlined").classes("w-40").on_value_change(
                lambda e: apply(target, attribute, e.value)
            )

        with ui.dialog() as dialog, ui.card().classes("w-[560px] max-w-full gap-2"):
            ui.label(
                tr(
                    "analysis_view.series_series_name_or_self_name_series_efcc44",
                    series_name_or_self__name_series_y=series.name
                    or self._name(series.y),
                )
            ).classes("text-lg font-semibold")
            ui.input(tr("analysis_view.legend_name_bd64fc"), value=series.name).props(
                "dense"
            ).classes("w-full").on(
                "blur", lambda e: apply(series, "name", e.sender.value or "")
            )
            ui.label(tr("analysis_view.trend_dae07c")).classes("text-sm font-semibold")
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(
                    _TRENDS, value=trend.kind, label=tr("analysis_view.type_3deb74")
                ).props("dense outlined").classes("w-44").on_value_change(
                    lambda e: apply(trend, "kind", e.value)
                )
                ui.number(
                    tr("analysis_view.polynomial_degree_d6affd"),
                    value=trend.degree,
                    min=1,
                    max=6,
                ).props("dense").classes("w-32").on_value_change(
                    lambda e: e.value and apply(trend, "degree", int(e.value))
                )
                ui.number(
                    tr("analysis_view.period_observations_43d86c"),
                    value=trend.period,
                    min=2,
                    max=1000,
                ).props("dense").classes("w-40").on_value_change(
                    lambda e: e.value and apply(trend, "period", int(e.value))
                )
                ui.switch(
                    tr("analysis_view.equation_295e0d"), value=trend.show_equation
                ).on_value_change(
                    lambda e: apply(trend, "show_equation", bool(e.value))
                )
                ui.switch(
                    tr("analysis_view.r_f6c77a"), value=trend.show_r2
                ).on_value_change(lambda e: apply(trend, "show_r2", bool(e.value)))
            ui.label(tr("analysis_view.uncertainty_88b2df")).classes(
                "text-sm font-semibold"
            )
            ui.label(
                tr("analysis_view.state_what_the_interval_means_nothing_is_71c899")
            ).classes("text-xs text-gray-600")
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(
                    _UNCERTAINTIES,
                    value=unc.kind,
                    label=tr("analysis_view.meaning_19cd7d"),
                ).props("dense outlined").classes("w-72").on_value_change(
                    lambda e: apply(unc, "kind", e.value)
                )
                ui.number(tr("analysis_view.amount_or_3232b8"), value=unc.amount).props(
                    "dense"
                ).classes("w-28").on_value_change(
                    lambda e: apply(unc, "amount", e.value)
                )
                ui.number(
                    tr("analysis_view.confidence_level_b76fc5"),
                    value=unc.level,
                    min=0.5,
                    max=0.999,
                    step=0.01,
                ).props("dense").classes("w-32").on_value_change(
                    lambda e: e.value and apply(unc, "level", float(e.value))
                )
                ui.switch(
                    tr("analysis_view.band_on_lines_44186e"), value=unc.band
                ).on_value_change(lambda e: apply(unc, "band", bool(e.value)))
            with ui.row().classes("items-end gap-2 flex-wrap"):
                field_select(unc, "minus", "± / minus field")
                field_select(unc, "plus", "Plus field")
                field_select(unc, "lower", "Lower endpoint")
                field_select(unc, "upper", "Upper endpoint")
            ui.label(tr("analysis_view.data_labels_325506")).classes(
                "text-sm font-semibold"
            )
            with ui.row().classes("items-end gap-2 flex-wrap"):
                ui.select(
                    _LABEL_MODES, value=labels.mode, label=tr("designer.label")
                ).props("dense outlined").classes("w-44").on_value_change(
                    lambda e: apply(labels, "mode", e.value)
                )
                ui.select(
                    _LABEL_CONTENT,
                    value=labels.content,
                    label=tr("analysis_view.shows_e7f76b"),
                ).props("dense outlined").classes("w-48").on_value_change(
                    lambda e: apply(labels, "content", e.value)
                )
                field_select(labels, "field", "Field")
                ui.number(
                    tr("analysis_view.decimals_2a4e3c"),
                    value=labels.decimals,
                    min=0,
                    max=12,
                ).props("dense").classes("w-24").on_value_change(
                    lambda e: apply(
                        labels, "decimals", None if e.value is None else int(e.value)
                    )
                )
                ui.switch(
                    tr("analysis_view.unit_f6b935"), value=labels.show_unit
                ).on_value_change(lambda e: apply(labels, "show_unit", bool(e.value)))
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
                            tr("analysis_view.c43bd3056019")
                            if pinned
                            else tr("analysis_view.1e499385abc8"),
                            icon="push_pin",
                            on_click=toggle_pin,
                        ).props("outline size=sm")
                    stable = bool(
                        self.session.snapshot
                        and self.session.snapshot.revision.stable_keys
                    )
                    if labels.pins and not stable:
                        ui.label(
                            tr("analysis_view.this_result_has_no_unique_key_so_b202c9")
                        ).classes("text-xs text-amber-700")
                    for pin in labels.pins:
                        with ui.row().classes("items-center gap-2"):
                            ui.label(
                                tr(
                                    "analysis_view.pinned_pin_key_d48f7f",
                                    pin_key=pin.key,
                                )
                            ).classes("text-sm")
                            for axis in ("dx", "dy"):
                                ui.number(
                                    tr(
                                        "analysis_view.move_axis_1_upper_px_19a762",
                                        axis_1_upper=axis[1].upper(),
                                    ),
                                    value=getattr(pin, axis),
                                ).props("dense").classes("w-28").on_value_change(
                                    lambda e, pin=pin, axis=axis: apply(
                                        pin, axis, float(e.value or 0)
                                    )
                                )

            render_pins()
            with ui.row().classes("w-full justify-end"):
                ui.button(
                    tr("analysis_view.close_bbfa77"), on_click=dialog.close
                ).props("flat")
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
            ui.notify(
                tr("analysis_view.there_is_no_result_to_export_yet_e34321"),
                type="warning",
            )
            return
        name = join_text(
            "", (c if c.isalnum() or c in "-_" else "_" for c in frozen.title)
        )
        if fmt == "csv":
            ui.download(rows_csv(frozen).encode("utf-8-sig"), f"{name}.csv")
        elif fmt == "tsv":
            ui.clipboard.write(rows_tsv(frozen))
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
            ui.notify(
                tr("analysis_view.there_is_no_chart_data_to_export_c58985"),
                type="warning",
            )
            return
        columns = list(dict.fromkeys(k for row in snapshot.plot.table for k in row))
        text = spreadsheet_csv(columns, columns, snapshot.plot.table)
        ui.download(text.encode("utf-8-sig"), "chart-data.csv")
        ui.notify(
            tr(
                "analysis_view.exported_snapshot_revision_describe_2947c1",
                snapshot_revision_describe=snapshot.revision.describe(),
            ),
            type="positive",
        )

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
            ui.notify(
                tr("analysis_view.there_is_no_chart_to_export_1afbdf"), type="warning"
            )
            return
        option = deepcopy(snapshot.plot.option)
        lines = [textwrap.fill(line, 100) for line in snapshot.plot.context]
        caption = join_text("\n", lines)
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
                ui.select(
                    {},
                    label=tr("analysis_view.fields_empty_all_numeric_6ef035"),
                    multiple=True,
                )
                .props("dense outlined use-chips")
                .classes("w-72")
            )
            self._stat_fields.on_value_change(
                lambda e: self._set_stats(
                    "fields", [self._ref(n) for n in e.value or []]
                )
            )
            self._stat_groups = (
                ui.select(
                    {}, label=tr("analysis_view.per_group_of_b3016a"), multiple=True
                )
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
                    tr("analysis_view.percentiles_a8827e"),
                    value=join_text(", ", (f"{p * 100:g}" for p in stats.percentiles)),
                )
                .props("dense outlined")
                .classes("w-40")
                .tooltip(tr("analysis_view.interpolated_at_position_n_1_p_of_8d49c4"))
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
                tr("analysis_view.enter_percentiles_between_0_and_100_e_23d62d"),
                type="warning",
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
                ui.label(
                    tr(
                        "analysis_view.group_caption_group_rows_rows_f59fd0",
                        group_caption=group.caption,
                        group_rows=group.rows,
                    )
                ).classes("text-sm font-semibold")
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
                        "label": source_text(h) if not h.startswith("P") else h,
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
            tr("analysis_view.a_calculated_column_is_an_expression_over_544ef8")
        ).classes("text-sm text-gray-600")
        self._formula_box = ui.column().classes("w-full gap-1")
        ui.button(
            tr("analysis_view.add_calculated_column_ce4990"),
            icon="add",
            on_click=lambda: self._formula_dialog(None),
        ).props("outline size=sm")
        ui.separator()
        ui.label(tr("analysis_view.vary_an_input_5a67d4")).classes(
            "text-sm font-semibold"
        )
        ui.label(
            tr("analysis_view.recomputes_one_calculated_column_while_a_single_61923a")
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
                ui.label(tr("analysis_view.no_calculated_columns_yet_56b0ff")).classes(
                    "text-sm text-gray-500"
                )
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
                                tr(
                                    "analysis_view.len_invalid_invalid_row_s_row_index_4ed6b3",
                                    len_invalid=len(invalid),
                                    index_1=index + 1,
                                    reason=reason,
                                )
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
                tr("analysis_view.f7020ae8b68b")
                if existing
                else tr("analysis_view.add_calculated_column_ce4990")
            ).classes("text-lg font-semibold")
            with ui.row().classes("w-full gap-2"):
                name = ui.input(
                    tr("analysis_view.name_709a23"),
                    value=existing.name if existing else "",
                ).classes("grow")
                unit = ui.input(
                    tr("analysis_view.unit_optional_84ed6b"),
                    value=existing.unit if existing else "",
                ).classes("w-32")
            expression = (
                ui.textarea(
                    tr("analysis_view.expression_97b695"),
                    value=existing.expression if existing else "",
                )
                .props("outlined autogrow input-class=font-mono spellcheck=false")
                .classes("w-full")
            )
            choices = {
                ident: (ident if ident == field else f"{ident}  ({field})")
                for ident, field in identifiers.items()
            }
            choices |= {f.name: f"{f.name}  (calculated)" for f in others}
            picker = (
                ui.select(
                    choices,
                    label=tr("analysis_view.insert_a_field_dd32f3"),
                    with_input=True,
                )
                .props("dense outlined")
                .classes("w-full")
            )

            def insert(event) -> None:
                if event.value:
                    expression.value = f"{expression.value or ''}{event.value}"
                    picker.value = None

            picker.on_value_change(insert)
            ui.label(
                tr("analysis_view.6fed68083491")
                + join_text(", ", function_names())
                + tr("analysis_view.ff9654c35819")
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
                        tr("analysis_view.use_letters_digits_and_for_the_name_8b237b"),
                        type="warning",
                    )
                    return
                if label in source_fields or any(f.name == label for f in others):
                    ui.notify(
                        tr("analysis_view.that_name_is_already_used_by_another_03d473"),
                        type="warning",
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
                ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
                ui.button(tr("analysis_view.save_column_27b3a0"), on_click=save).props(
                    "color=primary"
                )
        dialog.open()

    def _render_sensitivity_controls(self) -> None:
        formulas = {f.id: f.name for f in self.analysis.formulas}
        current = self.analysis.sensitivity
        self._sensitivity_controls.clear()
        with self._sensitivity_controls:
            if not formulas:
                ui.label(
                    tr("analysis_view.add_a_calculated_column_first_6c0a5d")
                ).classes("text-sm text-gray-500")
                return
            committed = self.session.committed
            inputs = list(committed.fields) if committed else []
            target = (
                ui.select(
                    formulas,
                    value=current.formula_id if current else None,
                    label=tr("analysis_view.output_4bed33"),
                )
                .props("dense outlined")
                .classes("w-44")
            )
            varied = (
                ui.select(
                    inputs,
                    value=self._name(current.input) if current else None,
                    label=tr("analysis_view.input_to_vary_87a662"),
                )
                .props("dense outlined")
                .classes("w-44")
            )
            low = (
                ui.number(
                    tr("analysis_view.from_3f6605"),
                    value=current.lower if current else None,
                )
                .props("dense")
                .classes("w-24")
            )
            high = (
                ui.number(
                    tr("analysis_view.to_ae79ea"),
                    value=current.upper if current else None,
                )
                .props("dense")
                .classes("w-24")
            )
            count = (
                ui.number(
                    tr("analysis_view.points_4b2a6a"),
                    value=current.points if current else 11,
                    min=2,
                    max=1001,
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
                        tr("analysis_view.choose_the_output_the_input_and_its_7e694d"),
                        type="warning",
                    )
                    return
                if not low.value < high.value:
                    ui.notify(
                        tr("analysis_view.from_must_be_below_to_b0f8d6"), type="warning"
                    )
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

            ui.button(tr("analysis_view.show_d97d1e"), on_click=apply).props(
                "outline size=sm"
            )
            ui.button(tr("analysis_view.clear_719ea3"), on_click=clear).props(
                "flat size=sm"
            )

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
                tr(
                    "analysis_view.formula_name_against_varied_other_inputs_from_39d79c",
                    formula_name=formula.name,
                    varied=varied,
                    keys_index_or_index_1=keys[index] or index + 1,
                    baseline_get_varied=baseline.get(varied),
                )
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
                    tr(
                        "analysis_view.len_invalid_point_s_could_not_be_d0d18b",
                        len_invalid=len(invalid),
                        varied=varied,
                        x=x,
                        reason=reason,
                    )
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
                tr(
                    "analysis_view.the_live_link_ended_session_stale_reason_b4f091",
                    session_stale_reason=session.stale_reason,
                )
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
            join_text(
                " · ",
                (
                    line
                    for line in plot.context
                    if render_value(line, "en").startswith(
                        ("Source =", "Category / X =", "Parameters:", "100% =")
                    )
                    or ": Value =" in render_value(line, "en")
                    or "rows contribute" in render_value(line, "en")
                ),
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
            tr("analysis_view.de26f79ae392")
            if revision.scope == "selected" and not revision.stable_keys
            else ""
        )
        if session.last_refresh:
            self._refreshed.set_text(
                tr(
                    "analysis_view.reread_at_session_last_refresh_h_m_fe3893",
                    session_last_refresh=session.last_refresh,
                )
            )
        if self._name_input.value != self.analysis.name:
            self._name_input.value = self.analysis.name
        if self._scope.value != self.analysis.scope:
            self._scope.value = self.analysis.scope

        fields = list(revision.fields)
        chart = self.analysis.chart
        extra = [self._name(k) for k in chart.x_keys]
        if self._x_keys.options != fields or self._x_keys.value != extra:
            self._x_keys.set_options(fields, value=[k for k in extra if k in fields])
        for select, ref in (
            (self._x, chart.x),
            (self._x_label, chart.x_label),
            (self._split, chart.split_by),
        ):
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
