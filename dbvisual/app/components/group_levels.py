"""Editors shared by sheet and report groupings, keyed by source field."""

from nicegui import ui

from dbvisual.app.grouping import nested_levels
from dbvisual.i18n import t


class GroupLevels:
    def __init__(self, selection, first_keys, first_caption):
        self.selection = selection
        self.keys = first_keys
        self.caption = first_caption
        self.box = ui.column().classes("w-full gap-1")
        self.controls = {}
        self.box.set_visibility(False)
        selection.on_value_change(lambda _: self.rebuild())

    def capture(self):
        return {
            key: {"extra": list(extra.value or []), "caption": label.value}
            for key, (extra, label) in self.controls.items()
        }

    def rebuild(self, saved=None):
        settings = self.capture() if saved is None else saved
        fields = self.selection.options
        self.controls.clear()
        self.box.clear()
        with self.box:
            for index, key in enumerate((self.selection.value or [])[1:], 2):
                if key not in fields:
                    continue
                entry = settings.get(key, {}) if isinstance(settings, dict) else {}
                if not isinstance(entry, dict):
                    entry = {}
                label = entry.get("caption")
                extra = [x for x in entry.get("extra") or [] if x in fields and x != key]
                with ui.row().classes("w-full items-center gap-2"):
                    ui.label(f"{index} · {key}").classes("text-sm")
                    keys = ui.select(fields, label=t("workspace.group_keys"), multiple=True,
                                     value=extra).props("dense outlined use-chips").classes("w-48")
                    caption = ui.select(fields, label=t("workspace.group_label"), clearable=True,
                                        value=label if label in fields else None
                                        ).props("dense outlined").classes("w-48")
                    self.controls[key] = (keys, caption)
        self.box.set_visibility(bool(self.controls))

    def levels(self):
        return nested_levels(self.selection.value or [], self.keys.value,
                             self.caption.value, self.capture())


class RatioFields:
    """Shared inputs for report and sheet percentage subtotals."""

    def __init__(self, operation):
        self.operation = operation
        with ui.column().classes("gap-1 w-full") as self.box:
            with ui.row().classes("items-end gap-2"):
                self.top = ui.select([], label=t("reports.numerator")).classes("w-48")
                self.bottom = ui.select([], label=t("reports.denominator")).classes("w-48")
            ui.label(t("reports.ratio_help")).classes("text-xs")
        self.box.set_visibility(operation.value == "ratio")
        operation.on_value_change(lambda e: self.box.set_visibility(e.value == "ratio"))

    def restore(self, fields, saved=None):
        config = self.capture() if saved is None else saved
        for key, widget in (("numerator", self.top), ("denominator", self.bottom)):
            name = config.get(key) if isinstance(config, dict) else None
            widget.set_options(fields, value=name if name in fields else None)

    def capture(self):
        return {"numerator": self.top.value, "denominator": self.bottom.value}

    def metric(self):
        from dbvisual.app.report_service import RatioOfSums

        if self.operation.value != "ratio":
            return self.operation.value
        if self.top.value and self.bottom.value:
            return RatioOfSums(self.top.value, self.bottom.value)
        return None
