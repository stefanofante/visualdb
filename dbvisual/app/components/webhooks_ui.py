"""Webhook management dialog, opened from a sheet or form.

Lists, creates, edits, tests and deletes the webhooks of a definition. The URL
is stored as a secret (never in the metadata DB). A webhook's row and its URL
live in two stores: the row is written first and taken back if the URL cannot be
stored, and on deletion the row goes first.
"""

from __future__ import annotations

import logging
from typing import Any

from nicegui import run, ui

from dbvisual.app.components.common import confirm, icon_button
from dbvisual.app.state import get_state
from dbvisual.app.webhooks import (
    check_webhook_url,
    render_body,
    send_test,
    webhook_secret_key,
)

logger = logging.getLogger("dbvisual.webhooks")

_EVENTS = ["created", "updated", "deleted"]


def open_webhooks_dialog(definition_id: int, table_name: str) -> None:
    """Open the webhook manager for a definition targeting ``table_name``."""
    state = get_state()

    with ui.dialog() as dialog, ui.card().classes("w-[640px] gap-3"):
        ui.label("Webhook").classes("text-lg font-semibold")
        ui.label(
            "HTTP POST (JSON) on create/update/delete to an external URL. "
            "The URL is treated as a secret and is not stored in clear text."
        ).classes("text-sm text-gray-500")
        listing = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            listing.clear()
            hooks = state.store.list_webhooks(definition_id)
            with listing:
                if not hooks:
                    ui.label("No webhooks.").classes("text-gray-500")
                for wh in hooks:
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(f"{wh['name']} · {', '.join(wh['events'])}").classes(
                            "text-sm"
                        )
                        with ui.row().classes("gap-1"):
                            icon_button(
                                "edit",
                                f"Edit webhook {wh['name']}",
                                lambda wh=wh: _edit(wh),
                                "flat dense size=sm",
                            )
                            icon_button(
                                "delete",
                                f"Delete webhook {wh['name']}",
                                lambda wh=wh: _delete(wh),
                                "flat dense color=negative size=sm",
                            )

        async def _delete(wh: dict[str, Any]) -> None:
            if not await confirm(
                f"Delete webhook “{wh['name']}”?",
                "Its notifications stop and its stored URL is removed.",
                "Delete",
            ):
                return
            state.store.delete_webhook(wh["id"])
            try:
                state.secrets.delete_secret(webhook_secret_key(wh["id"]))
            except Exception:
                logger.exception("Could not remove the stored URL of a deleted webhook")
            refresh()

        def _edit(wh: dict[str, Any] | None) -> None:
            _editor(definition_id, table_name, wh, refresh)

        with ui.row().classes("w-full justify-between"):
            ui.button("Add webhook", icon="add", on_click=lambda: _edit(None)).props(
                "color=primary"
            )
            ui.button("Close", on_click=dialog.close).props("flat")
        refresh()
    dialog.open()


def _editor(
    definition_id: int, table_name: str, wh: dict[str, Any] | None, on_saved
) -> None:
    """New/edit webhook editor dialog."""
    state = get_state()
    existing_url = state.secrets.get_secret(webhook_secret_key(wh["id"])) if wh else ""

    with ui.dialog() as dlg, ui.card().classes("w-[560px] gap-3"):
        ui.label("New webhook" if wh is None else "Edit webhook").classes(
            "text-lg font-semibold"
        )
        name = ui.input("Name", value=(wh or {}).get("name", "")).classes("w-full")
        url = ui.input("URL (secret)", value=existing_url or "", password=True).classes(
            "w-full"
        )
        ui.label("Events").classes("text-sm font-medium")
        selected = set((wh or {}).get("events", ["created"]))
        boxes = {e: ui.checkbox(e, value=e in selected) for e in _EVENTS}
        mode = ui.toggle(
            {"default": "Body default", "custom": "Body custom"},
            value=(wh or {}).get("body_mode", "default"),
        )
        template = ui.textarea(
            "Body template (placeholders {{field}}, {{field:formatted}}, {{field:bare}})",
            value=(wh or {}).get("body_template", "") or "",
        ).classes("w-full")

        def _events() -> list[str]:
            return [e for e, b in boxes.items() if b.value]

        async def test() -> None:
            """Send one sample body now and report what the endpoint answered."""
            sample = {"id": 1, "example": "value", table_name: "example"}
            body = render_body(sample, mode.value, template.value or None)
            if not url.value:
                ui.notify("Enter a URL to test.", type="warning")
                return
            test_button.disable()
            try:
                problem = await run.io_bound(send_test, url.value, body)
            finally:
                test_button.enable()
            if problem is None:
                ui.notify("The endpoint accepted the test request.", type="positive")
            else:
                ui.notify(f"Test failed. {problem}", type="negative")

        def save() -> None:
            if not name.value or not _events():
                ui.notify("Name and at least one event are required.", type="negative")
                return
            if not url.value:
                ui.notify("Enter the URL to notify.", type="negative")
                return
            try:
                check_webhook_url(url.value)
            except ValueError as exc:
                ui.notify(str(exc), type="negative")
                return
            if wh is None:
                webhook_id = state.store.create_webhook(
                    definition_id,
                    table_name,
                    name.value,
                    _events(),
                    mode.value,
                    template.value or None,
                )
            else:
                webhook_id = wh["id"]
                state.store.update_webhook(
                    webhook_id,
                    name=name.value,
                    events=_events(),
                    body_mode=mode.value,
                    body_template=template.value or None,
                )
            try:
                state.secrets.set_secret(webhook_secret_key(webhook_id), url.value)
            except Exception as exc:
                logger.exception("Could not store a webhook URL")
                if wh is None:
                    # Without its URL the new webhook could never fire.
                    state.store.delete_webhook(webhook_id)
                ui.notify(
                    "The URL could not be stored in the system keychain "
                    f"({type(exc).__name__}); the webhook was not saved.",
                    type="negative",
                )
                return
            dlg.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            test_button = ui.button("Test", on_click=test).props("outline")
            ui.button("Cancel", on_click=dlg.close).props("flat")
            ui.button("Save", on_click=save).props("color=primary")
    dlg.open()
