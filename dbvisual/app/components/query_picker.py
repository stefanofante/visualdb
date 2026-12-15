"""Connection, main table, columns and related tables: the inputs of a new query.

The "New sheet", "New form" and "New report" dialogs all start from these four
choices and turn them into a :class:`QuerySpec` with the shared query builder.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from collections.abc import Callable
from typing import Any

from nicegui import run, ui

from dbvisual.app.query_builder import build_queryspec, related_candidates
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.core.introspect import get_columns, list_tables
from dbvisual.core.queryspec import QuerySpec


class QueryPicker:
    """Inputs that reflect a saved connection and assemble a query-spec.

    ``report`` receives a message to show next to the dialog's buttons ("" to
    clear it). ``on_connection`` is called with the saved connection row (or
    ``None``) whenever the selection changes, before its schema is read.
    """

    def __init__(
        self,
        report: Callable[[str], None],
        *,
        related_label: str = tr("ui.85a00413c5cf"),
        on_connection: Callable[[dict[str, Any] | None], None] | None = None,
    ) -> None:
        self._state = get_state()
        self._report = report
        self._related_label = related_label
        self._on_connection = on_connection
        self.metadata: Any = None
        self._main: ui.select | None = None
        self._columns: ui.select | None = None
        self._related: ui.select | None = None
        conns = self._state.store.list_connections()
        from dbvisual.core.resources import captions
        from dbvisual.app.workspace import active_id
        self.connection = ui.select(
            captions(conns),
            label=tr("query_picker.connection_6512ee"),
        ).classes("w-full")
        if not conns:
            ui.link(
                tr("query_picker.add_a_connection_first_47da60"), "/connections"
            ).classes("text-sm")
        self._box = ui.column().classes("w-full gap-3")
        self.connection.on_value_change(lambda _e: self._load())
        if active_id() in self.connection.options:
            self.connection.value = active_id()

    @property
    def connection_id(self) -> int | None:
        value = self.connection.value
        return int(value) if value is not None else None

    def show_tables(self, visible: bool) -> None:
        """Show or hide the table inputs (a custom-SQL report does not use them)."""
        self._box.set_visibility(visible)

    def saved_connection(self) -> dict[str, Any] | None:
        cid = self.connection_id
        return self._state.store.get_connection(cid) if cid is not None else None

    async def _load(self) -> None:
        """Reflect the chosen connection's schema off the UI thread."""
        self._box.clear()
        self.metadata = self._main = self._columns = self._related = None
        conn = self.saved_connection()
        if self._on_connection:
            self._on_connection(conn)
        if conn is None:
            return
        self._report(tr("query_picker.ae59bdeda663"))
        try:
            resolved = await run.io_bound(
                lambda: resolve_saved_engine(conn, self._state.secrets, refresh=True)
            )
        except Exception as exc:
            self._report(
                tr("master_detail.the_schema_could_not_be_read_exc_a66934", exc=exc)
            )
            return
        if resolved is None or self.connection_id != conn["id"]:
            return  # shutting down, or the user already picked another connection
        self._report("")
        _engine, metadata = resolved
        self.metadata = metadata
        with self._box:
            self._main = ui.select(
                list_tables(metadata), label=tr("query_picker.main_table_464f77")
            ).classes("w-full")
            self._columns = ui.select(
                {}, label=tr("query_picker.columns_cf723c"), multiple=True
            ).classes("w-full")
            self._related = ui.select(
                {}, label=self._related_label, multiple=True
            ).classes("w-full")
            self._main.on_value_change(lambda _e: self._on_main())

    def _on_main(self) -> None:
        table = self._main.value if self._main else None
        if not table or self._columns is None or self._related is None:
            return
        names = [c.name for c in get_columns(self.metadata, table)]
        self._columns.set_options(names, value=names)
        self._related.set_options(
            list(dict.fromkeys(related_candidates(self.metadata, table))), value=[]
        )

    def spec(self) -> QuerySpec:
        """Return the query-spec for the current choices.

        Raises ``ValueError`` with a message for the user when a choice is
        missing or a related table cannot be joined unambiguously.
        """
        if self.metadata is None or self._main is None or not self._main.value:
            raise ValueError(
                tr("query_picker.choose_a_connection_and_its_main_table_dbb785")
            )
        return build_queryspec(
            self.metadata,
            self._main.value,
            list((self._columns.value if self._columns else None) or []),
            list((self._related.value if self._related else None) or []),
        )
