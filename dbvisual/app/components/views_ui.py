"""Saved-views dialog: save, load, lock and delete named views of a definition.

A *view* stores what the page's ``capture`` callback returns: the search text
and the grouping settings (column filters set in the grid are not part of it).
Views are ``private`` (listed only for the identity that saved them) or
``shared`` (listed for everyone), and may be ``locked``: a locked view cannot be
deleted or overwritten until it is unlocked. The identity is the self-declared
local email, so private views are a convenience, not a protection.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from nicegui import ui

from dbvisual.app.components.common import icon_button
from dbvisual.app.identity import get_identity
from dbvisual.app.state import get_state

__all__ = ["open_views_dialog"]


def open_views_dialog(
    definition_id: int,
    capture: Callable[[], dict[str, Any]],
    apply_config: Callable[[dict[str, Any]], None],
) -> None:
    """Open the saved-views manager for ``definition_id``."""
    state = get_state()
    identity = get_identity() or None

    with ui.dialog() as dialog, ui.card().classes("w-[620px] gap-3"):
        ui.label("Saved views").classes("text-lg font-semibold")
        ui.label(
            "A view keeps the search text and the grouping. Private views are "
            "listed only for the current identity; shared views for everyone. "
            "Unlock a locked view before deleting it."
        ).classes("text-xs text-gray-500")
        listing = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            listing.clear()
            rows = state.store.list_views(definition_id, identity)
            with listing:
                if not rows:
                    ui.label("No saved views.").classes("text-gray-500")
                for v in rows:
                    with ui.row().classes("w-full items-center justify-between"):
                        tags = v["scope"] + (" - locked" if v["locked"] else "")
                        ui.label(f"{v['name']} ({tags})").classes("text-sm")
                        with ui.row().classes("gap-1"):
                            ui.button(
                                "Load",
                                icon="open_in_new",
                                on_click=lambda v=v: _load(v),
                            ).props("flat dense size=sm")
                            icon_button(
                                "lock_open" if v["locked"] else "lock",
                                f"{'Unlock' if v['locked'] else 'Lock'} view {v['name']}",
                                lambda v=v: _set_locked(v, not v["locked"]),
                                "flat dense size=sm",
                            )
                            remove = icon_button(
                                "delete",
                                f"Delete view {v['name']}",
                                lambda v=v: _delete(v),
                                "flat dense color=negative size=sm",
                            )
                            if v["locked"]:
                                remove.disable()

        def _load(v: dict[str, Any]) -> None:
            apply_config(v["config"])
            dialog.close()
            ui.notify(f"View '{v['name']}' loaded.", type="positive")

        def _delete(v: dict[str, Any]) -> None:
            if not state.store.delete_view(v["id"]):
                # Locked meanwhile from another window, or already gone.
                ui.notify("This view is locked or no longer exists.", type="warning")
            refresh()

        def _set_locked(v: dict[str, Any], locked: bool) -> None:
            state.store.update_view(v["id"], locked=locked)
            refresh()

        ui.separator()
        with ui.row().classes("w-full items-end gap-2"):
            name = ui.input("New view name").classes("grow")
            scope = ui.select(
                {"private": "Private", "shared": "Shared"},
                value="private",
                label="Scope",
            ).classes("w-32")
            locked = ui.checkbox("Locked")

            def _save() -> None:
                if not name.value:
                    ui.notify("Enter a name.", type="warning")
                    return
                state.store.create_view(
                    definition_id,
                    name.value,
                    capture(),
                    scope=scope.value,
                    locked=bool(locked.value),
                    owner_identity=identity,
                )
                name.value = ""
                refresh()
                ui.notify("View saved.", type="positive")

            ui.button("Save current", icon="save", on_click=_save).props(
                "color=primary"
            )

        with ui.row().classes("w-full justify-end"):
            ui.button("Close", on_click=dialog.close).props("flat")
        refresh()
    dialog.open()
