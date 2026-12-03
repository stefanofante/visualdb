"""Reusable editable AG Grid component for Sheets.

Wraps ``ui.aggrid`` and tracks edits so the owning page can persist them through
the core CRUD helpers. Only columns flagged editable in the :class:`SheetView`
(main-table, non-PK) can be modified; related lookup columns are read-only.

Only AG Grid *community* features are used: inline editing, per-column sort and
filter, and quick-filter search. Range-based clipboard copy and row grouping are
Enterprise features, so the grid offers a TSV copy button, a paste dialog and a
"Group by" control that sorts rows so equal values sit together.

Row dictionaries carry three bookkeeping entries next to the data (a client row
id, the list of invalid fields and a new-row flag). Their key names are chosen at
construction so they can never collide with a database column, whatever it is
called; always go through ``self._ID`` / ``self._ERR`` / ``self._NEW``.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import csv
import io
import json
from typing import Any

from nicegui import ui

from dbvisual.app.analysis.dataset import matches_search
from dbvisual.app.components.common import apply_grid_view
from dbvisual.app.exports import spreadsheet_csv
from dbvisual.app.formula import FormulaError, evaluate
from dbvisual.app.numeric import aggregate, plain_number, rounded, to_number
from dbvisual.app.sheet_service import SheetView
from dbvisual.app.validation import FieldRule, validate_field

# Client-side conditional styling: negative numbers red; invalid cells underlined.
_STYLE = (
    "<style>"
    ".dbv-negative{color:#dc2626;font-weight:600;}"
    ".dbv-invalid{border-bottom:2px solid #dc2626 !important;background:#fef2f2;}"
    "</style>"
)


def _free_key(preferred: str, taken: set[str]) -> str:
    """Return ``preferred``, lengthened with underscores until unused."""
    key = preferred
    while key in taken:
        key += "_"
    taken.add(key)
    return key


class SheetGrid:
    """An editable grid bound to a :class:`SheetView` and its row data.

    Optional ``rules`` (field -> :class:`FieldRule`) enable per-cell validation,
    ``formulas`` (field -> expression) enable computed columns, and ``totals``
    (field -> ``"sum"|"avg"|"count"``) render a live pinned bottom row that
    respects the active quick filter.

    A formula whose field is a query column replaces that column's displayed
    value (and is saved with the row when the column is editable); any other
    formula field is shown as an extra read-only column.
    """

    def __init__(
        self,
        view: SheetView,
        rows: list[dict[str, Any]],
        *,
        rules: dict[str, FieldRule] | None = None,
        formulas: dict[str, str] | None = None,
        totals: dict[str, str] | None = None,
        attachment_fields: list[str] | None = None,
        attachments: Any | None = None,
        app_id: int = 0,
    ) -> None:
        self.view = view
        self.rules = rules or {}
        self.formulas = formulas or {}
        self.totals = totals or {}
        self.attachment_fields = attachment_fields or []
        from dbvisual.meta.attachments import AttachmentDraft

        self._attachments = (
            AttachmentDraft(attachments, app_id) if attachments is not None else None
        )
        self._app_id = app_id
        taken = {c.field for c in view.columns} | set(self.formulas)
        self._listeners: list[Any] = []
        self.filter_model: dict[str, Any] = {}  # AG Grid filter model, by field
        self.sort_model: tuple[dict[str, Any], ...] = ()  # in sort order
        self.selected_ids: set[str] = set()
        self._ID = _free_key("__id__", taken)
        self._ERR = _free_key("__err__", taken)
        self._NEW = _free_key("__newRow", taken)
        self._load(rows)
        self._build()

    def _refresh(self) -> None:
        """Send the rows as they are now to the browser grid.

        The grid element keeps its own copy of the options it was given, so a
        value changed in ``self.rows`` is not in that copy. Pushing the options
        without the current rows would put the loaded values back on screen
        and make an edit look lost, although it is kept here and saved.
        """
        pinned = getattr(self, "_pinned_totals", [])
        # NiceGUI observes nested option changes. Keep its reconnect snapshot
        # current without scheduling update_grid(), which recreates AG Grid.
        with self.grid.props.suspend_updates():
            self.grid.options["rowData"] = self.rows
            self.grid.options["pinnedBottomRowData"] = pinned
        # Updating the mounted grid preserves filters, sorting, scroll and
        # selected row ids. Rebuilding the widget discarded that context on edit.
        self.grid.run_grid_method("setGridOption", "rowData", self.rows)
        self.grid.run_grid_method("setGridOption", "pinnedBottomRowData", pinned)

    # -- view state shared with live analysis ---------------------------------

    def on_change(self, callback) -> None:
        """Call ``callback()`` after any change to the data or to the view.

        Fired on a cell edit, an added, pasted or deleted row, a reload, and a
        change of search, column filter, sort or selection.
        """
        self._listeners.append(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            callback()

    async def _on_filter_changed(self, _event: Any = None) -> None:
        self.filter_model = await self.grid.run_grid_method("getFilterModel") or {}
        self._notify()

    async def _on_sort_changed(self, _event: Any = None) -> None:
        state = await self.grid.run_grid_method("getColumnState") or []
        sorted_columns = [c for c in state if c.get("sort")]
        sorted_columns.sort(key=lambda c: c.get("sortIndex") or 0)
        self.sort_model = tuple(
            {"colId": c["colId"], "sort": c["sort"]} for c in sorted_columns
        )
        self._notify()

    async def _on_selection_changed(self, _event: Any = None) -> None:
        selected = await self.grid.get_selected_rows()
        self.selected_ids = {r[self._ID] for r in selected if self._ID in r}
        self._notify()

    def data_fields(self, row: dict[str, Any]) -> dict[str, Any]:
        """``row`` without the grid's bookkeeping entries."""
        return {
            k: v for k, v in row.items() if k not in (self._ID, self._ERR, self._NEW)
        }

    def edits(
        self,
    ) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Unsaved changes: ``(changed values by row id, new rows, deleted originals)``.

        Changed values hold only the fields that differ from the loaded row.
        """
        changed: dict[str, dict[str, Any]] = {}
        for rid in self._dirty_ids:
            row, original = self._by_id.get(rid), self._orig_by_id.get(rid, {})
            if row is None:
                continue
            delta = {
                c.field: row.get(c.field)
                for c in self.view.columns
                if row.get(c.field) != original.get(c.field)
            }
            if delta:
                changed[rid] = delta
        inserts = [
            self.data_fields(r)
            for r in self.rows
            if r[self._ID] not in self._existing_ids
        ]
        return changed, inserts, list(self._deleted)

    def original(self, rid: str) -> dict[str, Any]:
        """The values row ``rid`` was loaded with."""
        return self._orig_by_id.get(rid, {})

    def loaded_rows(self) -> list[dict[str, Any]]:
        """The page as loaded from the database (no edits), in page order."""
        return [self._orig_by_id[rid] for rid in self._existing_order]

    def selected_originals(self) -> list[dict[str, Any]]:
        """The loaded values of the selected rows that exist in the database."""
        return [
            self._orig_by_id[rid]
            for rid in self.selected_ids
            if rid in self._orig_by_id
        ]

    def _load(self, rows: list[dict[str, Any]]) -> None:
        """Take ``rows`` as the saved state of the page and reset edit tracking."""
        self._id_seq = 0
        self.rows: list[dict[str, Any]] = []
        self._orig_by_id: dict[str, dict[str, Any]] = {}
        for raw in rows:
            row = self._tag(dict(raw))
            # Copy the database values before formulas overwrite any of them:
            # the copy is what optimistic locking compares against on save.
            self._orig_by_id[row[self._ID]] = self._snapshot(row)
            self._apply_formulas(row)
            row[self._ERR] = []
            self.rows.append(row)
        self._by_id: dict[str, dict[str, Any]] = {r[self._ID]: r for r in self.rows}
        self._existing_ids: set[str] = set(self._by_id)
        self._existing_order: list[str] = [r[self._ID] for r in self.rows]
        self._dirty_ids: set[str] = set()
        self._deleted: list[dict[str, Any]] = []
        self.selected_ids: set[str] = set()  # row ids are reassigned by a reload

    # -- row identity -------------------------------------------------------

    def _tag(self, row: dict[str, Any]) -> dict[str, Any]:
        """Attach a stable client id used by AG Grid's ``getRowId``."""
        row[self._ID] = str(self._id_seq)
        self._id_seq += 1
        return row

    def _new_row(self, values: dict[str, Any]) -> dict[str, Any]:
        """Register an unsaved row built from ``values`` and return it."""
        row = self._tag(dict(values))
        self._apply_formulas(row)
        row[self._ERR] = []
        row[self._NEW] = True
        self.rows.append(row)
        self._by_id[row[self._ID]] = row
        return row

    def _snapshot(self, row: dict[str, Any]) -> dict[str, Any]:
        """Copy the original field values of ``row`` (for optimistic locking)."""
        return {c.field: row.get(c.field) for c in self.view.columns}

    # -- formulas & validation ---------------------------------------------

    def _apply_formulas(self, row: dict[str, Any]) -> None:
        for field, expr in self.formulas.items():
            try:
                row[field] = evaluate(expr, row)
            except FormulaError:
                # A blank cell is the visible sign of a failing formula (for
                # instance a division by an empty column on this row).
                row[field] = None

    def _validate_row(self, row: dict[str, Any]) -> dict[str, list[str]]:
        errs: dict[str, list[str]] = {}
        for field, rule in self.rules.items():
            msgs = validate_field(rule, row.get(field))
            if msgs:
                errs[field] = msgs
        row[self._ERR] = list(errs.keys())
        return errs

    def validate_all(self) -> dict[str, dict[str, list[str]]]:
        """Validate every row; return ``{row_id: {field: [messages]}}``."""
        all_errs: dict[str, dict[str, list[str]]] = {}
        for row in self.rows:
            errs = self._validate_row(row)
            if errs:
                all_errs[row[self._ID]] = errs
        self._refresh()
        return all_errs

    def has_errors(self) -> bool:
        """True if any row currently fails validation."""
        return any(self._validate_row(r) for r in self.rows)

    # -- UI -----------------------------------------------------------------

    def _column_defs(self) -> list[dict[str, Any]]:
        defs: list[dict[str, Any]] = [{"field": self._ID, "hide": True}]
        for col in self.view.columns:
            is_formula = col.field in self.formulas
            editable = (
                col.editable
                and not is_formula
                and col.field not in self.attachment_fields
            )
            class_rules: dict[str, str] = {}
            if editable:
                class_rules["dbv-negative"] = "typeof x === 'number' && x < 0"
            if col.field in self.rules:
                # Mark the cell when its field is listed in the row's error array.
                err = json.dumps(self._ERR)
                class_rules["dbv-invalid"] = (
                    f"params.data && params.data[{err}] && "
                    f"params.data[{err}].indexOf({json.dumps(col.field)}) >= 0"
                )
            defs.append(
                {
                    "field": col.field,
                    "headerName": col.header + (" ƒ" if is_formula else ""),
                    "headerTooltip": f"Sheet formula: {self.formulas[col.field]}"
                    if is_formula
                    else col.header,
                    "editable": editable,
                    "sortable": True,
                    "filter": True,
                    "resizable": True,
                    "cellClassRules": class_rules,
                }
            )
            if col.field in self.view.assigned_keys and not is_formula:
                defs[-1].pop("editable")
                defs[-1][":editable"] = (
                    f"p => !!p.data && p.data[{json.dumps(self._NEW)}] === true"
                )
        for field in self._computed_fields():
            defs.append(
                {
                    "field": field,
                    "headerName": f"{field} ƒ",
                    "headerTooltip": f"Sheet formula: {self.formulas[field]}",
                    "editable": False,
                    "sortable": True,
                    "filter": True,
                    "resizable": True,
                }
            )
        return defs

    def _computed_fields(self) -> list[str]:
        """Formula fields that are not query columns (display-only)."""
        known = {c.field for c in self.view.columns}
        return [f for f in self.formulas if f not in known]

    def _build(self) -> None:
        ui.add_head_html(_STYLE)
        with ui.row().classes("dbv-grid-tools w-full items-center gap-2"):
            self._search = (
                ui.input(placeholder=tr("grid.search_6d7a30"))
                .props("dense clearable")
                .classes("w-64")
            )
            self._search.on_value_change(lambda e: self._on_search(e.value))

            def tool(icon: str, label: str, handler, extra: str = "") -> None:
                button = (
                    ui.button(icon=icon, on_click=handler)
                    .props(f'flat dense {extra} aria-label="{label}"')
                    .tooltip(label)
                )
                if not self.view.pk_fields and label in (
                    "Add row",
                    "Delete selected rows",
                    "Paste from Excel (TSV)",
                ):
                    button.disable()

            tool("add", "Add row", self.add_row)
            tool(
                "delete", "Delete selected rows", self.delete_selected, "color=negative"
            )
            tool("content_copy", "Copy (TSV)", self.copy_tsv)
            tool("content_paste", "Paste from Excel (TSV)", self._paste_dialog)
            tool("download", "Export CSV for spreadsheets", self.export_csv)
            if self.attachment_fields and self._attachments is not None:
                tool(
                    "attach_file",
                    "Attachments (selected row)",
                    self._attachments_dialog,
                )
            groupable = {c.field: c.header for c in self.view.columns}
            self._group = (
                ui.select(groupable, label=tr("grid.group_by_8f0d8d"), multiple=True)
                .props("dense outlined")
                .classes("w-56")
                .tooltip(tr("grid.sorts_the_rows_so_equal_values_sit_1df5ae"))
            )
            self._group.on_value_change(lambda e: self._apply_grouping(e.value or []))

        self.grid = ui.aggrid(
            {
                "columnDefs": self._column_defs(),
                "rowData": self.rows,
                "rowSelection": "multiple",
                "defaultColDef": {"flex": 1, "minWidth": 100},
                "stopEditingWhenCellsLoseFocus": True,
                "suppressFieldDotNotation": True,
                "pinnedBottomRowData": [],
                ":getRowId": f"(params) => params.data[{json.dumps(self._ID)}]",
            }
        ).classes("w-full h-[60vh]")
        self.grid.on("cellValueChanged", self._on_cell_changed)
        # The filter, sort and selection the user sets live in the browser.
        # They are mirrored here so that an analysis and the exports can use
        # exactly the rows the grid shows.
        self.grid.on("filterChanged", self._on_filter_changed, args=["source"])
        self.grid.on("sortChanged", self._on_sort_changed, args=["source"])
        self.grid.on("selectionChanged", self._on_selection_changed, args=["source"])
        self._recompute_totals()

    def _on_search(self, text: str | None) -> None:
        """React to the quick-filter input: filter rows and refresh totals."""
        self._set_quick_filter(text)
        self._recompute_totals()

    def capture_view(self) -> dict[str, Any]:
        """Return the current view config (search text and group-by fields)."""
        return {
            "search": self._search.value or "",
            "group_by": list(self._group.value or []),
        }

    def apply_view(self, config: dict[str, Any]) -> None:
        """Apply a saved view config (search text and group-by fields)."""
        self._search.value = config.get("search", "")
        group_by = config.get("group_by", [])
        self._group.value = group_by
        self._set_quick_filter(self._search.value)
        self._apply_grouping(group_by)
        self._recompute_totals()

    def apply_analysis_view(
        self,
        search: str,
        column_filters: dict[str, Any],
        sort: list[dict[str, Any]],
        selected_keys: set[str],
        key_of,
    ) -> None:
        """Show the view a saved analysis was saved with.

        ``key_of(original row)`` gives the canonical key of a row; rows of the
        current page whose key is in ``selected_keys`` become selected.
        """
        self._search.value = search or ""
        self._set_quick_filter(self._search.value)
        selected = [
            rid
            for rid, original in self._orig_by_id.items()
            if key_of(original) in selected_keys
        ]
        apply_grid_view(self.grid, column_filters, sort, self._ID, selected)
        self._recompute_totals()

    # -- editing state ------------------------------------------------------

    def _on_cell_changed(self, event: Any) -> None:
        data = event.args.get("data") if isinstance(event.args, dict) else None
        if not data or self._ID not in data:
            return
        rid = data[self._ID]
        row = self._by_id.get(rid)
        field = event.args.get("colId")
        if (
            row is None
            or field not in self.view.writable_fields(rid not in self._existing_ids)
            or field in self.formulas
            or field in self.attachment_fields
        ):
            return
        row[field] = data.get(field)
        self._apply_formulas(row)
        self._validate_row(row)
        if rid in self._existing_ids:
            self._dirty_ids.add(rid)
        self._recompute_totals()
        self._refresh()

    def add_row(self) -> None:
        """Append a blank editable row (persisted as an insert on save)."""
        self._new_row({c.field: None for c in self.view.columns})
        self._recompute_totals()
        self._refresh()

    async def delete_selected(self) -> None:
        """Remove the selected rows; existing rows are queued for deletion."""
        selected = await self.grid.get_selected_rows()
        ids = {r[self._ID] for r in selected if self._ID in r}
        if not ids:
            ui.notify(tr("grid.no_row_selected_7b2076"), type="warning")
            return
        for rid in ids:
            if rid in self._existing_ids:
                self._deleted.append(self._orig_by_id[rid])
            self._dirty_ids.discard(rid)
        self.rows = [r for r in self.rows if r.get(self._ID) not in ids]
        self._by_id = {r[self._ID]: r for r in self.rows}
        self._recompute_totals()
        self._refresh()

    # -- attachments --------------------------------------------------------

    @property
    def attachment_draft(self):
        return self._attachments

    async def _attachments_dialog(self) -> None:
        """Manage attachments of the selected row's first attachment field."""
        from dbvisual.app.sheet_attachments import (
            record_key,
        )
        from dbvisual.meta.attachments import dump_metadata, load_metadata

        selected = await self.grid.get_selected_rows()
        if len(selected) != 1:
            ui.notify(tr("grid.select_exactly_one_row_4f64a2"), type="warning")
            return
        row = self._by_id.get(selected[0].get(self._ID))
        if row is None:
            return
        choices = [f for f in self.attachment_fields if f in self.view.editable_fields]
        if not choices:
            return
        # A new row has no key yet; its uploads are read from the draft.
        key = record_key(self.view, row) if row[self._ID] in self._existing_ids else ""

        with ui.dialog() as dialog, ui.card().classes("w-[520px] gap-2"):
            selector = ui.select(
                choices, value=choices[0], label=tr("grid.attachment_field_a94cfd")
            )
            listing = ui.column().classes("w-full gap-1")

            def render() -> None:
                field = selector.value
                listing.clear()
                with listing:
                    for meta in load_metadata(row.get(field)):
                        with ui.row().classes("items-center gap-2"):
                            ui.icon("attach_file")
                            ui.label(f"{meta['filename']} ({meta['size']} B)").classes(
                                "text-sm"
                            )
                            ui.button(
                                icon="download", on_click=lambda m=meta: _download(m)
                            ).props(
                                f'flat dense aria-label="Download {meta["filename"]}"'
                            ).tooltip(tr("form_field.download_a479c9"))
                            ui.button(
                                icon="delete", on_click=lambda m=meta: _remove(m)
                            ).props(
                                "flat dense color=negative size=sm "
                                f'aria-label="Remove {meta["filename"]}"'
                            ).tooltip(tr("form_field.remove_applied_on_save_04f4c6"))

            def _download(meta: dict[str, Any]) -> None:
                try:
                    content = self._attachments.read(key, meta["id"])
                except (OSError, ValueError):
                    ui.notify(
                        tr("form_field.this_file_is_no_longer_in_the_df7324"),
                        type="warning",
                    )
                    return
                ui.download(content, meta["filename"])

            def _remove(meta: dict[str, Any]) -> None:
                field = selector.value
                row[field] = dump_metadata(
                    [m for m in load_metadata(row.get(field)) if m["id"] != meta["id"]]
                )
                if row[self._ID] in self._existing_ids:
                    self._dirty_ids.add(row[self._ID])
                self._refresh()
                render()

            async def _on_upload(event: Any) -> None:
                field = selector.value
                item = self._attachments.upload(
                    event.file.name, await event.file.read(), event.file.content_type
                )
                row[field] = dump_metadata([*load_metadata(row.get(field)), item])
                if row[self._ID] in self._existing_ids:
                    self._dirty_ids.add(row[self._ID])
                self._refresh()
                render()

            render()
            ui.upload(on_upload=_on_upload, auto_upload=True).classes("w-full")
            selector.on_value_change(lambda _: render())
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
        dialog.open()

    def collect_changes(
        self,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(inserts, updates, deletes)`` as field-keyed row dicts."""
        inserts = [r for r in self.rows if r[self._ID] not in self._existing_ids]
        updates = [self._by_id[i] for i in self._dirty_ids if i in self._by_id]
        return inserts, updates, list(self._deleted)

    def collect_changes_with_originals(
        self,
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        """Like :meth:`collect_changes` plus the original values of updated rows.

        The originals (parallel to ``updates``) let the caller build optimistic-
        locking guards.
        """
        inserts, updates, deletes = self.collect_changes()
        originals = [self._orig_by_id.get(r[self._ID], {}) for r in updates]
        return inserts, updates, deletes, originals

    def reload(self, rows: list[dict[str, Any]]) -> None:
        """Replace all data with freshly loaded rows and reset edit tracking."""
        # Client ids are reassigned for a new database page, so an old selected
        # id must not accidentally select a different record at that position.
        self.grid.run_grid_method("deselectAll")
        self._load(rows)
        self._recompute_totals()
        self._refresh()

    # -- totals -------------------------------------------------------------

    def _filtered_rows(self) -> list[dict[str, Any]]:
        """Rows the grid's quick filter keeps: every typed word occurs in a cell."""
        words = [w for w in (self._search.value or "").casefold().split() if w]
        if not words:
            return self.rows
        fields = tuple(self._visible_fields())
        return [r for r in self.rows if matches_search(r, words, fields)]

    @property
    def search_text(self) -> str:
        return self._search.value or ""

    def _recompute_totals(self) -> None:
        """Rebuild the pinned bottom row of column totals over filtered rows.

        Called after every change to the rows or the search, so it is also the
        point where listeners (live analysis) are told.
        """
        self._notify()
        if not self.totals:
            return
        rows = self._filtered_rows()
        pinned: dict[str, Any] = {self._ID: "__totals__"}
        label_placed = False
        for f in self._visible_fields():
            if f in self.totals:
                agg = self.totals[f]
                if agg == "count":
                    pinned[f] = sum(row.get(f) is not None for row in rows)
                    continue
                nums = [n for n in (to_number(r.get(f)) for r in rows) if n is not None]
                value = aggregate(nums, "avg" if agg == "avg" else "sum")
                # A total a float cannot hold is shown as exact text.
                pinned[f] = plain_number(rounded(value, 4) if agg == "avg" else value)
            elif not label_placed:
                pinned[f] = "Σ"
                label_placed = True
        self._pinned_totals = [pinned]
        self._refresh()

    # -- grid actions -------------------------------------------------------

    def _set_quick_filter(self, text: str | None) -> None:
        self.grid.run_grid_method("setGridOption", "quickFilterText", text or "")

    def _apply_grouping(self, fields: list[str]) -> None:
        """Sort by the chosen columns, in order, so equal values are adjacent.

        Collapsible row groups need AG Grid Enterprise; a multi-column sort is
        the community-edition equivalent and clears when no field is chosen.
        """
        known = {c.field for c in self.view.columns}
        state = [
            {"colId": field, "sort": "asc", "sortIndex": index}
            for index, field in enumerate(f for f in fields if f in known)
        ]
        self.grid.run_grid_method(
            "applyColumnState", {"state": state, "defaultState": {"sort": None}}
        )

    def _visible_fields(self) -> list[str]:
        return [c.field for c in self.view.columns] + self._computed_fields()

    def _headers(self) -> list[str]:
        return [c.header for c in self.view.columns] + self._computed_fields()

    async def _shown_rows(self) -> list[dict[str, Any]] | None:
        """The rows the grid shows, filtered and sorted, as the server's copies.

        The browser says which rows pass its filters and in which order; the
        values come from the server so they are exact. ``None`` after telling
        the user that the grid did not answer.
        """
        try:
            shown = await self.grid.get_client_data(
                timeout=10, method="filtered_sorted"
            )
        except TimeoutError:
            ui.notify(
                tr("grid.the_grid_did_not_answer_try_again_4e9952"), type="warning"
            )
            return None
        return [
            self._by_id[r[self._ID]] for r in shown if r.get(self._ID) in self._by_id
        ]

    def _exported(self, verb: str, count: int) -> None:
        """Say what an export or a copy contained."""
        text = f"{verb} {count:,} row{'' if count == 1 else 's'} of this page as shown"
        if any(self.collect_changes()):
            text += ", unsaved edits included"
        ui.notify(f"{text}.", type="positive")

    async def export_csv(self) -> None:
        """Download the rows as shown (column filters and sort applied).

        The file is written on the server so text cells can be neutralised for
        spreadsheet programs; see :func:`dbvisual.app.exports.spreadsheet_csv`.
        """
        rows = await self._shown_rows()
        if rows is None:
            return
        text = spreadsheet_csv(self._headers(), self._visible_fields(), rows)
        ui.download(text.encode("utf-8-sig"), "sheet.csv")
        self._exported("Exported", len(rows))

    async def copy_tsv(self) -> None:
        """Copy the rows as shown to the clipboard as Excel-friendly TSV."""
        rows = await self._shown_rows()
        if rows is None:
            return
        ui.clipboard.write(self.to_tsv(rows))
        self._exported("Copied", len(rows))

    def to_tsv(self, rows: list[dict[str, Any]] | None = None) -> str:
        """Serialize the visible columns of ``rows`` (default: every loaded row)."""
        fields = self._visible_fields()
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, dialect="excel-tab")
        writer.writerow(self._headers())
        writer.writerows(
            [row.get(f) for f in fields]
            for row in (self.rows if rows is None else rows)
        )
        return stream.getvalue()

    def import_tsv(self, text: str, has_header: bool = True) -> int:
        """Map labelled columns by name so skipped keys never shift cell values."""
        writable = (
            self.view.writable_fields(True)
            - set(self.attachment_fields)
            - self.formulas.keys()
        )
        editable = [col.field for col in self.view.columns if col.field in writable]
        records = csv.reader(io.StringIO(text, newline=""), dialect="excel-tab")
        if has_header:
            headers = next(records, [])
            known = {col.header: col.field for col in self.view.columns}
            if any(h in known for h in headers):
                editable = [known.get(h) for h in headers]
        added = 0
        for cells in records:
            if not cells:
                continue
            row: dict[str, Any] = {c.field: None for c in self.view.columns}
            for field, value in zip(editable, cells):
                if field in writable:
                    row[field] = value if value != "" else None
            self._new_row(row)
            added += 1
        if added:
            self._recompute_totals()
            self._refresh()
        return added

    def _paste_dialog(self) -> None:
        with ui.dialog() as dialog, ui.card().classes("w-[560px] gap-3"):
            ui.label(tr("grid.paste_from_excel_tsv_89eaa9")).classes(
                "text-lg font-semibold"
            )
            ui.label(tr("grid.paste_the_cells_copied_from_excel_with_8c2f61")).classes(
                "text-sm text-gray-500"
            )
            area = ui.textarea(placeholder=tr("grid.col1_col2_aba6e1")).classes(
                "w-full h-40"
            )
            header = ui.checkbox(tr("grid.first_row_is_a_header_2f0a21"), value=True)

            def do_import() -> None:
                n = self.import_tsv(area.value or "", has_header=header.value)
                dialog.close()
                ui.notify(tr("grid.added_n_rows_cc94ab", n=n), type="positive")

            with ui.row().classes("w-full justify-end gap-2"):
                ui.button(tr("grid.import_d6fbc9"), on_click=do_import).props(
                    "color=primary"
                )
                ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()
