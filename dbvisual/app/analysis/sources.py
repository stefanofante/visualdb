"""How a Sheet and a Report feed a live analysis.

Each source answers the same questions for its editor: what is committed in the
database for the whole filtered query, what is unsaved, and what view the user
set. The session combines the answers; the sources contain no analysis logic.

A sheet shows one database page at a time, while its analysis covers every row
of the filtered query (up to the report row limit). The two are separate reads
of the same query with the same parameters and the same connection, hence the
same session identity and row-level security.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from typing import Any

from sqlalchemy import Engine, MetaData

from dbvisual.app.analysis.dataset import Draft, ViewState, row_key
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.editor_query import collect_params
from dbvisual.app.formula import FormulaError, evaluate
from dbvisual.app.numeric import to_number
from dbvisual.app.report_service import DEFAULT_REPORT_ROWS, ReportSpec, load_report
from dbvisual.core.compiler import compile_select
from dbvisual.core.introspect import resolve_table
from dbvisual.core.rowstream import CancelToken, Rows, fetch_limited


def default_analysis(rows: Rows, key_fields: list[str], name: str) -> AnalysisSpec:
    """A first chart for a result: the first numeric field by the first category."""
    sample = rows.rows[:200]
    numeric = [
        f
        for f in rows.fields
        if f not in key_fields
        and any(
            to_number(r.get(f)) is not None and not isinstance(r.get(f), (str, bool))
            for r in sample
        )
    ]
    category = next(
        (
            f
            for f in rows.fields
            if f not in key_fields
            and f not in numeric
            and any(r.get(f) is not None for r in sample)
        ),
        None,
    )
    chart = Chart(
        type="column" if category else "histogram",
        x=FieldRef.source(category) if category else None,
        series=[Series(y=FieldRef.source(numeric[0]), aggregate="sum")]
        if numeric
        else [],
    )
    return AnalysisSpec(name=name, chart=chart)


class SheetSource:
    """Feeds an analysis from an open sheet: its query, its grid and its draft."""

    kind = "sheet"

    def __init__(
        self,
        definition: dict[str, Any],
        engine: Engine,
        metadata: MetaData,
        spec,
        view,
        grid,
        pager,
    ) -> None:
        self.title = definition["name"]
        self.definition_id = definition["id"]
        self.back_url = f"/sheets/{definition['id']}"
        self.key_fields = list(view.pk_fields)
        self.engine, self.metadata = engine, metadata
        self._engine, self._metadata, self._spec = engine, metadata, spec
        self._grid, self._pager = grid, pager

    @property
    def params(self):
        return collect_params(self._spec.params, self._pager.values)

    @property
    def formulas(self):
        return self._grid.formulas

    async def locate(self, key):
        """Locate a keyed record, keeping the current page and drafts where possible."""
        from nicegui import ui

        for row in self._grid.rows:
            if self._key(row) == key:
                rid = row[self._grid._ID]
                self._grid.grid.run_row_method(rid, "setSelected", True, True)
                self._grid.grid.run_grid_method(
                    "ensureIndexVisible", self._grid.rows.index(row), "middle"
                )
                return
        # A query page change follows the normal draft guard. Read pages using
        # the same query parameters rather than assuming display order is key order.
        from dbvisual.app.editor_query import fetch_page
        from nicegui import run

        index = 0
        while True:
            page = await run.io_bound(
                fetch_page,
                self._engine,
                self._metadata,
                self._spec,
                self._pager.values,
                index,
                self._pager.size,
            )
            if any(self._key(row) == key for row in page.rows):
                await self._pager.load(index)
                for row in self._grid.rows:
                    if self._key(row) == key:
                        self._grid.grid.run_row_method(
                            row[self._grid._ID], "setSelected", True, True
                        )
                        self._grid.grid.run_grid_method(
                            "ensureIndexVisible", self._grid.rows.index(row), "middle"
                        )
                return
            if not page.has_next:
                break
            index += 1
        ui.notify(tr("sources.this_record_is_no_longer_in_the_6d52a5"), type="warning")

    def load(self, cancel: CancelToken) -> Rows:
        values = collect_params(self._spec.params, self._pager.values)
        statement = compile_select(self._spec, self._metadata, values)
        keys = list(resolve_table(self._metadata, self._spec.main_table).primary_key)
        if keys:
            statement = statement.order_by(*keys)
        with self._engine.connect() as conn:
            rows = fetch_limited(
                conn, statement, limit=DEFAULT_REPORT_ROWS, cancel=cancel
            )
        # The sheet's own formula columns are part of each row for the analysis.
        extra = [f for f in self._grid.formulas if f not in rows.fields]
        return Rows([*rows.fields, *extra], rows.rows, rows.truncated)

    def _key(self, row: dict[str, Any]) -> str | None:
        return row_key(row, self.key_fields)

    def draft(self) -> Draft:
        changed, inserted, deleted = self._grid.edits()
        updated = {}
        for rid, delta in changed.items():
            key = self._key(self._grid.original(rid))
            if key is not None:
                updated[key] = delta
        return Draft(
            updated=updated,
            inserted=tuple(inserted),
            deleted=frozenset(k for k in map(self._key, deleted) if k is not None),
        )

    def view_state(self) -> ViewState:
        grid = self._grid
        return ViewState(
            search=grid.search_text,
            column_filters=dict(grid.filter_model),
            sort=tuple(grid.sort_model),
            selected_keys=frozenset(
                k for k in map(self._key, grid.selected_originals()) if k is not None
            ),
            page_keys=frozenset(
                k for k in map(self._key, grid.loaded_rows()) if k is not None
            ),
        )

    def units(self) -> dict[str, str]:
        return {}

    def row_formulas(self, row: dict[str, Any]) -> None:
        self._grid._apply_formulas(row)


class SavedSheetSource:
    """Feeds a reader from a saved sheet whose editor is not open.

    The whole query is read with the sheet's default parameters. There is no
    grid, hence no draft, no grid filter and no selection: the result is the
    saved data, and "current page" is the whole result.
    """

    kind = "sheet"

    def __init__(
        self, definition: dict[str, Any], engine: Engine, metadata: MetaData, sheet
    ) -> None:
        self.title = definition["name"]
        self.definition_id = definition["id"]
        self.back_url = f"/sheets/{definition['id']}"
        self.engine, self.metadata = engine, metadata
        self._spec, self._formulas = sheet.spec, dict(sheet.formulas)
        self._sheet=sheet
        self._bindings={}
        table = resolve_table(metadata, sheet.spec.main_table)
        names = {
            c.name: (c.alias or c.name)
            for c in sheet.spec.columns
            if c.table == sheet.spec.main_table
        }
        wanted = [c.name for c in table.primary_key]
        self.key_fields = (
            [names[name] for name in wanted]
            if wanted and all(name in names for name in wanted)
            else []
        )
        # The view of a reader without a grid: empty unless its owner sets it.
        self.search = ""
        self.column_filters: dict[str, Any] = {}
        self.sort: tuple[dict[str, Any], ...] = ()

    def load(self, cancel: CancelToken) -> Rows:
        from dbvisual.app.publications import scalar_inputs
        self._bindings=scalar_inputs(self._sheet.bindings,self._sheet.connection_id)
        statement = compile_select(
            self._spec, self.metadata, collect_params(self._spec.params, {})
        )
        keys = list(resolve_table(self.metadata, self._spec.main_table).primary_key)
        if keys:
            statement = statement.order_by(*keys)
        with self.engine.connect() as conn:
            rows = fetch_limited(
                conn, statement, limit=DEFAULT_REPORT_ROWS, cancel=cancel
            )
        extra = [f for f in self._formulas if f not in rows.fields]
        return Rows([*rows.fields, *extra], rows.rows, rows.truncated)

    def draft(self) -> Draft:
        return Draft()

    def view_state(self) -> ViewState:
        return ViewState(
            search=self.search,
            column_filters=dict(self.column_filters),
            sort=tuple(self.sort),
        )

    def units(self) -> dict[str, str]:
        return {}

    def row_formulas(self, row: dict[str, Any]) -> None:
        for field, expression in self._formulas.items():
            try:
                row[field] = evaluate(expression, {**self._bindings,**row})
            except FormulaError:
                row[field] = None  # as in the sheet: a failing formula is blank


class ReportSource:
    """Feeds an analysis from an open report; the report grid shows the same rows."""

    kind = "report"

    def __init__(
        self,
        definition: dict[str, Any],
        engine: Engine,
        metadata: MetaData,
        report: ReportSpec,
    ) -> None:
        self.title = definition["name"]
        self.definition_id = definition["id"]
        self.back_url = f"/reports/{definition['id']}"
        self.engine, self.metadata = engine, metadata
        self._engine, self._metadata, self._report = engine, metadata, report
        # A builder report keeps the primary key of its main table in the query.
        self.key_fields: list[str] = []
        if report.source == "builder" and report.spec is not None:
            table = resolve_table(metadata, report.spec.main_table)
            wanted = [c.name for c in table.primary_key]
            names = {
                c.name: (c.alias or c.name)
                for c in report.spec.columns
                if c.table == report.spec.main_table
            }
            if wanted and all(name in names for name in wanted):
                self.key_fields = [names[name] for name in wanted]
        elif report.source == "custom":
            # The author's declared key; each result is checked for a complete,
            # distinct key before selections or pins rely on it.
            self.key_fields = list(report.key_fields)
        # Set by the page: parameter values and row limit of the next load, and
        # the view the user has in the report grid. Until the page sets them,
        # the defaults of the report's parameters apply (a notebook reads a
        # saved report this way).
        self.params: dict[str, Any] = {}
        self._params_problem = ""
        try:
            self.params = collect_params(report.params, {})
        except ValueError as exc:
            self._params_problem = str(exc)
        self.limit: int | None = DEFAULT_REPORT_ROWS
        self.search = ""
        self.column_filters: dict[str, Any] = {}
        self.sort: tuple[dict[str, Any], ...] = ()
        self.selected_keys: frozenset[str] = frozenset()

    def load(self, cancel: CancelToken) -> Rows:
        if self._params_problem and not self.params:
            raise ValueError(self._params_problem)
        return load_report(
            self._engine,
            self._metadata,
            self._report,
            self.params,
            limit=self.limit,
            cancel=cancel,
        )

    def draft(self) -> Draft:
        return Draft()  # a report never has unsaved data

    def view_state(self) -> ViewState:
        return ViewState(
            search=self.search,
            column_filters=dict(self.column_filters),
            sort=tuple(self.sort),
            selected_keys=self.selected_keys,
            page_keys=None,  # a report shows its whole result: page == all rows
        )

    def units(self) -> dict[str, str]:
        return {}

    def row_formulas(self, row: dict[str, Any]) -> None:
        return None
