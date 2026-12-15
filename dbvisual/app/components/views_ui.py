"""Saved-views dialog: save, load, lock and delete named views of a definition.

A *view* stores what the page's ``capture`` callback returns: the search text
and the grouping settings (column filters set in the grid are not part of it).
Views are ``private`` (listed only for the identity that saved them) or
``shared`` (listed for everyone), and may be ``locked``: a locked view cannot be
deleted or overwritten until it is unlocked. The identity is the self-declared
local email, so private views are a convenience, not a protection.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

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
        ui.label(tr("views_ui.saved_views_c0c4da")).classes("text-lg font-semibold")
        ui.label(tr("views_ui.a_view_keeps_the_search_text_and_6612b3")).classes(
            "text-xs text-gray-500"
        )
        listing = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            listing.clear()
            rows = state.store.list_views(definition_id, identity)
            with listing:
                if not rows:
                    ui.label(tr("views_ui.no_saved_views_8267e2")).classes(
                        "text-gray-500"
                    )
                for v in rows:
                    with ui.row().classes("w-full items-center justify-between"):
                        tags = v["scope"] + (" - locked" if v["locked"] else "")
                        ui.label(f"{v['name']} ({tags})").classes("text-sm")
                        with ui.row().classes("gap-1"):
                            ui.button(
                                tr("views_ui.load_ddcb77"),
                                icon="open_in_new",
                                on_click=lambda v=v: _load(v),
                            ).props("flat dense size=sm")
                            icon_button(
                                "lock_open" if v["locked"] else "lock",
                                tr(
                                    "views_ui.unlock_if_v_locked_else_lock_view_81418e",
                                    Unlock_if_v_locked_else_Lock="Unlock"
                                    if v["locked"]
                                    else "Lock",
                                    v_name=v["name"],
                                ),
                                lambda v=v: _set_locked(v, not v["locked"]),
                                "flat dense size=sm",
                            )
                            remove = icon_button(
                                "delete",
                                tr(
                                    "views_ui.delete_view_v_name_cdf7ac",
                                    v_name=v["name"],
                                ),
                                lambda v=v: _delete(v),
                                "flat dense color=negative size=sm",
                            )
                            if v["locked"]:
                                remove.disable()

        def _load(v: dict[str, Any]) -> None:
            apply_config(v["config"])
            dialog.close()
            ui.notify(
                tr("views_ui.view_v_name_loaded_4d35f0", v_name=v["name"]),
                type="positive",
            )

        def _delete(v: dict[str, Any]) -> None:
            if not state.store.delete_view(v["id"]):
                # Locked meanwhile from another window, or already gone.
                ui.notify(
                    tr("views_ui.this_view_is_locked_or_no_longer_5b7b78"),
                    type="warning",
                )
            refresh()

        def _set_locked(v: dict[str, Any], locked: bool) -> None:
            state.store.update_view(v["id"], locked=locked)
            refresh()

        ui.separator()
        with ui.row().classes("w-full items-end gap-2"):
            name = ui.input(tr("views_ui.new_view_name_d8badb")).classes("grow")
            scope = ui.select(
                {
                    "private": tr("views_ui.private_237dfa"),
                    "shared": tr("views_ui.shared_50d0d8"),
                },
                value="private",
                label=tr("views_ui.scope_4651a3"),
            ).classes("w-32")
            locked = ui.checkbox(tr("views_ui.locked_a79888"))

            def _save() -> None:
                if not name.value:
                    ui.notify(tr("common.enter_a_name_86c810"), type="warning")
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
                ui.notify(tr("views_ui.view_saved_a7bb15"), type="positive")

            ui.button(
                tr("views_ui.save_current_287c47"), icon="save", on_click=_save
            ).props("color=primary")

        with ui.row().classes("w-full justify-end"):
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
        refresh()
    dialog.open()
