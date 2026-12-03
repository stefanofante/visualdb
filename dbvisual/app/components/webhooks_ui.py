"""Webhook management dialog, opened from a sheet or form.

Lists, creates, edits, tests and deletes the webhooks of a definition. The URL
is stored as a secret (never in the metadata DB). A webhook's row and its URL
live in two stores: the row is written first and taken back if the URL cannot be
stored, and on deletion the row goes first.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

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
        ui.label(tr("webhooks_ui.webhook_3ac282")).classes("text-lg font-semibold")
        ui.label(
            tr("webhooks_ui.http_post_json_on_create_update_delete_6f2fec")
        ).classes("text-sm text-gray-500")
        listing = ui.column().classes("w-full gap-2")

        def refresh() -> None:
            listing.clear()
            hooks = state.store.list_webhooks(definition_id)
            with listing:
                if not hooks:
                    ui.label(tr("webhooks_ui.no_webhooks_082244")).classes(
                        "text-gray-500"
                    )
                for wh in hooks:
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label(
                            f"{wh['name']} · {join_text(', ', wh['events'])}"
                        ).classes("text-sm")
                        with ui.row().classes("gap-1"):
                            icon_button(
                                "edit",
                                tr(
                                    "webhooks_ui.edit_webhook_wh_name_d4deac",
                                    wh_name=wh["name"],
                                ),
                                lambda wh=wh: _edit(wh),
                                "flat dense size=sm",
                            )
                            icon_button(
                                "delete",
                                tr(
                                    "webhooks_ui.delete_webhook_wh_name_83827c",
                                    wh_name=wh["name"],
                                ),
                                lambda wh=wh: _delete(wh),
                                "flat dense color=negative size=sm",
                            )

        async def _delete(wh: dict[str, Any]) -> None:
            if not await confirm(
                tr("webhooks_ui.delete_webhook_wh_name_ab9d5a", wh_name=wh["name"]),
                tr("webhooks_ui.its_notifications_stop_and_its_stored_url_09b1ee"),
                tr("analysis_host.delete_f6fdbe"),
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
            ui.button(
                tr("webhooks_ui.add_webhook_29e740"),
                icon="add",
                on_click=lambda: _edit(None),
            ).props("color=primary")
            ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                "flat"
            )
        refresh()
    dialog.open()


def _editor(
    definition_id: int, table_name: str, wh: dict[str, Any] | None, on_saved
) -> None:
    """New/edit webhook editor dialog."""
    state = get_state()
    existing_url = state.secrets.get_secret(webhook_secret_key(wh["id"])) if wh else ""

    with ui.dialog() as dlg, ui.card().classes("w-[560px] gap-3"):
        ui.label(
            tr("webhooks_ui.bd2d43112019")
            if wh is None
            else tr("webhooks_ui.3a98d43a5602")
        ).classes("text-lg font-semibold")
        name = ui.input(
            tr("analysis_view.name_709a23"), value=(wh or {}).get("name", "")
        ).classes("w-full")
        url = ui.input(
            tr("webhooks_ui.url_secret_9a53f9"), value=existing_url or "", password=True
        ).classes("w-full")
        ui.label(tr("webhooks_ui.events_c5497b")).classes("text-sm font-medium")
        selected = set((wh or {}).get("events", ["created"]))
        boxes = {e: ui.checkbox(e, value=e in selected) for e in _EVENTS}
        mode = ui.toggle(
            {
                "default": tr("webhooks_ui.body_default_8047b0"),
                "custom": tr("webhooks_ui.body_custom_ed5a51"),
            },
            value=(wh or {}).get("body_mode", "default"),
        )
        template = ui.textarea(
            tr(
                "webhooks_ui.body_template_placeholders_field_field_formatted_field_c45e8d"
            ),
            value=(wh or {}).get("body_template", "") or "",
        ).classes("w-full")

        def _events() -> list[str]:
            return [e for e, b in boxes.items() if b.value]

        async def test() -> None:
            """Send one sample body now and report what the endpoint answered."""
            sample = {"id": 1, "example": "value", table_name: "example"}
            body = render_body(sample, mode.value, template.value or None)
            if not url.value:
                ui.notify(tr("webhooks_ui.enter_a_url_to_test_b0f87b"), type="warning")
                return
            test_button.disable()
            try:
                problem = await run.io_bound(send_test, url.value, body)
            finally:
                test_button.enable()
            if problem is None:
                ui.notify(
                    tr("webhooks_ui.the_endpoint_accepted_the_test_request_d8a91e"),
                    type="positive",
                )
            else:
                ui.notify(
                    tr("webhooks_ui.test_failed_problem_b55fd2", problem=problem),
                    type="negative",
                )

        def save() -> None:
            if not name.value or not _events():
                ui.notify(
                    tr("webhooks_ui.name_and_at_least_one_event_are_77e61a"),
                    type="negative",
                )
                return
            if not url.value:
                ui.notify(
                    tr("webhooks_ui.enter_the_url_to_notify_cbdf22"), type="negative"
                )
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
                    tr(
                        "webhooks_ui.the_url_could_not_be_stored_in_6d2281",
                        type_exc___name=type(exc).__name__,
                    ),
                    type="negative",
                )
                return
            dlg.close()
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            test_button = ui.button(tr("webhooks_ui.test_640ab2"), on_click=test).props(
                "outline"
            )
            ui.button(tr("common.cancel"), on_click=dlg.close).props("flat")
            ui.button(tr("common.save"), on_click=save).props("color=primary")
    dlg.open()
