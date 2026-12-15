"""Configurable form field widget.

Renders the appropriate NiceGUI input for a :class:`FieldConfig` and the column's
data type, supports available-value dropdowns (label may differ from the saved
value), per-field validation with visual marking, conditional hide/disable, and
an attachment field type backed by :class:`AttachmentStore`.

Date, time and date-time fields are text inputs holding the ISO 8601 value that
is sent to the database (``2026-03-01``, ``14:30:00``, ``2026-03-01T14:30:00``);
the picker popups only write into that text, so a value can always be typed.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

import re
from datetime import date, datetime, time
from typing import Any, Callable

from nicegui import ui

from dbvisual.app.form_service import FieldConfig
from dbvisual.app.validation import validate_field
from dbvisual.meta.attachments import (
    AttachmentDraft,
    dump_metadata,
    load_metadata,
)


# SQL type names that hold numbers. Anchored at the start so that types such as
# INTERVAL or POINT, which merely contain "int", are not taken for numbers.
_NUMERIC_TYPE = re.compile(
    r"(big|small|tiny|medium|huge|u)?int(eger)?\b|int\d|numeric|decimal|number"
    r"|float|double|real|money"
)

# Picker masks; ``[T]`` is a literal T in Quasar's mask syntax.
_MASKS = {
    "date": "YYYY-MM-DD",
    "time": "HH:mm:ss",
    "datetime": "YYYY-MM-DD[T]HH:mm:ss",
}


def _resolve_input(config: FieldConfig, col_type: str, has_options: bool) -> str:
    """Pick the concrete input kind from config, column type and options."""
    if config.input != "auto":
        return config.input
    if has_options:
        return "dropdown"
    t = col_type.lower().strip()
    if _NUMERIC_TYPE.match(t):
        return "number"
    if "timestamp" in t or "datetime" in t:
        return "datetime"
    if "date" in t:
        return "date"
    if t.startswith("time"):
        return "time"
    if "bool" in t:
        return "checkbox"
    return "text"


class FormField:
    """A single bound, validated form field."""

    def __init__(
        self,
        config: FieldConfig,
        *,
        editable: bool = True,
        col_type: str = "",
        options: list[dict[str, Any]] | None = None,
        on_change: Callable[[], None] | None = None,
        attachments: AttachmentDraft | None = None,
        record_key: str = "",
        app_id: int = 0,
    ) -> None:
        self.config = config
        self.editable = editable
        self.options = options or []
        self._on_change = on_change
        self._attachments = attachments
        self._record_key = record_key
        self._app_id = app_id
        self._kind = _resolve_input(config, col_type, bool(self.options))
        self._widget: Any = None
        self._build()

    # -- construction -------------------------------------------------------

    def _build(self) -> None:
        with ui.column().classes("gap-0 w-full") as self.container:
            label = self.config.label or self.config.field
            if self._kind == "attachment":
                self._build_attachment(label)
            elif self._kind == "dropdown":
                mapping = {o["value"]: o["label"] for o in self.options}
                self._widget = ui.select(
                    mapping,
                    label=label,
                    with_input=self.config.available.allow_new,
                ).classes("w-full")
            elif self._kind == "multiline":
                self._widget = ui.textarea(label=label).classes("w-full")
            elif self._kind == "number":
                self._widget = ui.number(label=label).classes("w-full")
            elif self._kind in _MASKS:
                self._build_temporal(label)
            elif self._kind == "checkbox":
                self._widget = ui.checkbox(label)
            else:
                self._widget = ui.input(label=label).classes("w-full")

            if not self.editable and self._widget is not None:
                self._widget.props("readonly")
            self._error = ui.label("").classes("text-xs text-red-600")

        if self._widget is not None and self._kind != "attachment":
            self._widget.on_value_change(lambda _e: self._changed())

    def _build_temporal(self, label: str) -> None:
        """A text input for the ISO value plus date and/or time picker popups."""
        mask = _MASKS[self._kind]
        hint = {"date": "YYYY-MM-DD", "time": "HH:MM:SS"}.get(
            self._kind, "YYYY-MM-DDTHH:MM:SS"
        )
        with ui.input(label, placeholder=hint).classes("w-full") as self._widget:
            if not self.editable:
                return
            pickers = []
            if self._kind in ("date", "datetime"):
                with ui.menu().props("no-parent-event") as date_menu:
                    ui.date(mask=mask).bind_value(self._widget)
                pickers.append(("event", tr("ui.629b7ca5d394"), date_menu))
            if self._kind in ("time", "datetime"):
                with ui.menu().props("no-parent-event") as time_menu:
                    ui.time(mask=mask).props("with-seconds format24h").bind_value(
                        self._widget
                    )
                pickers.append(("schedule", tr("ui.e4db8c2a8db3"), time_menu))
            with self._widget.add_slot("append"):
                for icon, tip, menu in pickers:
                    ui.icon(icon).on("click", menu.open).classes(
                        "cursor-pointer"
                    ).tooltip(tip)

    def _build_attachment(self, label: str) -> None:
        ui.label(label).classes("text-sm font-medium")
        self._att_value = ""  # JSON metadata string mirrored to the DB column
        self._att_list = ui.column().classes("gap-1")
        self._render_attachments()
        if self.editable and self._attachments is not None:
            ui.upload(on_upload=self._on_upload, auto_upload=True).props(
                "flat dense"
            ).classes("w-full")

    # -- attachment handling ------------------------------------------------

    def _render_attachments(self) -> None:
        self._att_list.clear()
        with self._att_list:
            for meta in load_metadata(self._att_value):
                with ui.row().classes("items-center gap-2"):
                    ui.icon("attach_file")
                    ui.label(f"{meta['filename']} ({meta['size']} B)").classes(
                        "text-sm"
                    )
                    if self._attachments is not None:
                        ui.button(
                            icon="download",
                            on_click=lambda m=meta: self._download(m),
                        ).props(
                            f'flat dense aria-label="Download {meta["filename"]}"'
                        ).tooltip(tr("form_field.download_a479c9"))
                    if not self.editable:
                        continue
                    ui.button(
                        icon="delete",
                        on_click=lambda m=meta: self._remove_attachment(m),
                    ).props(
                        "flat dense color=negative size=sm "
                        f'aria-label="Remove {meta["filename"]}"'
                    ).tooltip(tr("form_field.remove_applied_on_save_04f4c6"))

    def _download(self, meta: dict[str, Any]) -> None:
        try:
            content = self._attachments.read(self._record_key, meta["id"])
        except (OSError, ValueError):
            ui.notify(
                tr("form_field.this_file_is_no_longer_in_the_df7324"), type="warning"
            )
            return
        ui.download(content, meta["filename"])

    async def _on_upload(self, event: Any) -> None:
        if self._attachments is None or not self.editable:
            return
        meta = self._attachments.upload(
            event.file.name, await event.file.read(), event.file.content_type
        )
        items = load_metadata(self._att_value)
        items.append(meta)
        self._att_value = dump_metadata(items)
        self._render_attachments()
        self._changed()

    def _remove_attachment(self, meta: dict[str, Any]) -> None:
        if not self.editable:
            return
        items = [m for m in load_metadata(self._att_value) if m["id"] != meta["id"]]
        self._att_value = dump_metadata(items)
        self._render_attachments()
        self._changed()

    # -- value & state ------------------------------------------------------

    @property
    def value(self) -> Any:
        if self._kind == "attachment":
            return self._att_value
        return self._widget.value if self._widget is not None else None

    @value.setter
    def value(self, new: Any) -> None:
        if self._kind == "attachment":
            self._att_value = new or ""
            self._render_attachments()
        elif self._widget is not None:
            self._widget.value = (
                new.isoformat() if isinstance(new, (date, time)) else new
            )

    def _changed(self) -> None:
        self.validate()
        if self._on_change:
            self._on_change()

    def validate(self) -> list[str]:
        """Validate the current value; mark the field and return error messages."""
        msgs = validate_field(self.config.rule, self.value)
        if self._kind in _MASKS and isinstance(self.value, str) and self.value:
            parse = {"date": date, "time": time}.get(self._kind, datetime)
            try:
                parse.fromisoformat(self.value)
            except ValueError:
                example = {"date": "2026-03-01", "time": "14:30:00"}.get(
                    self._kind, "2026-03-01T14:30:00"
                )
                msgs = [*msgs, tr("validation.iso_format", example=example)]
        self._error.set_text(join_text("; ", msgs))
        if self._widget is not None:
            if msgs:
                self._widget.props("error")
            else:
                self._widget.props(remove="error")
        return msgs

    def set_state(self, hidden: bool = False, disabled: bool = False) -> None:
        """Apply conditional visibility / enabled state (from form rules)."""
        self.container.set_visibility(not hidden)
        if self._widget is not None:
            self._widget.set_enabled(not disabled)
