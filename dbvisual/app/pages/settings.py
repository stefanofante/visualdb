"""Centralized Settings page (single source of truth for app configuration).

Orchestrates the existing modules — it does not reimplement them:
* AI: ``app/ai/settings`` + ``meta/secrets`` (API keys under ``ai:<provider>``).
* Identity / RLS: ``app/identity``.
* General: ``app/app_settings`` (startup mode) + the user data directory path.

Secrets are never shown in clear text: API keys display as *set / not set*.
"""

from __future__ import annotations

from nicegui import run, ui

from dbvisual.app.ai.provider import DEFAULT_MODELS, PROVIDER_LABELS
from dbvisual.app.ai.settings import (
    AIConfig,
    delete_api_key,
    get_ai_config,
    get_api_key,
    has_api_key,
    save_api_key,
    set_ai_config,
    test_provider,
)
from dbvisual.app.app_settings import data_dir, get_startup_mode, set_startup_mode
from dbvisual.app.identity import get_identity, set_identity
from dbvisual.app.rls import RLS_ROLE_NOTE
from dbvisual.app.rest_api import issue_token, token_key
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state


@ui.page("/settings")
def settings_page() -> None:
    """Render the centralized settings page."""
    state = get_state()

    with frame(active="/settings"):
        ui.label("Settings").classes("text-2xl font-bold")

        from dbvisual.app.appearance import change
        from dbvisual.app.app_settings import get_appearance

        appearance = get_appearance()
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label("Appearance").classes("text-lg font-semibold")
            ui.select(
                {"compact": "Compact", "standard": "Standard", "large": "Large"},
                label="Display density",
                value=appearance["display_density"],
                on_change=lambda e: change("display_density", e.value),
            ).classes("w-full")
            ui.select(
                {"system": "System", "light": "Light", "dark": "Dark"},
                label="Theme",
                value=appearance["theme"],
                on_change=lambda e: change("theme", e.value),
            ).classes("w-full")
            ui.label(
                "Applied immediately and saved automatically. System follows your operating system while DBVisual is open."
            ).classes("text-sm")

        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label("Local REST API").classes("text-lg font-semibold")
            apps = {r["id"]: r["name"] for r in state.store.list_applications()}
            selector = ui.select(apps, label="Application").classes("w-full")
            ui.label(
                "Issue a token to export and manage this application’s definitions. "
                "Revoking it disables access immediately. The token lets a local "
                "program create, replace and delete those definitions, so give it "
                "only to tools you trust."
            ).classes("text-sm")
            if not apps:
                ui.label(
                    "There are no applications yet. Create a sheet, form or report "
                    "first."
                ).classes("text-sm text-gray-500")

            def manage(revoke=False):
                app_id = selector.value
                if app_id is None:
                    ui.notify("Choose an application.")
                    return
                if revoke:
                    state.secrets.delete_secret(token_key(app_id))
                    ui.notify("Token revoked.")
                    return
                token = issue_token(app_id)
                with ui.dialog().props("persistent") as dialog, ui.card():
                    ui.label("Copy this token now. Issuing another replaces it.")
                    ui.label(f"Application ID: {app_id}")
                    ui.input("Bearer token", value=token).props("readonly").classes(
                        "w-96 max-w-full"
                    )
                    ui.button("Close", on_click=dialog.close)
                dialog.open()

            with ui.row():
                ui.button("Issue or rotate token", on_click=lambda: manage())
                ui.button("Revoke token", on_click=lambda: manage(True)).props("flat")
        # --- AI ------------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label("AI assistant").classes("text-lg font-semibold")
            ui.label(
                "Off by default. When using the AI, the schema (table/column names) and "
                "requests are sent to the chosen cloud provider (per-token cost is on you)."
            ).classes("text-xs text-amber-700")
            cfg = get_ai_config()
            enabled = ui.switch("Enable AI", value=cfg.enabled)
            provider = ui.select(
                PROVIDER_LABELS, label="Provider", value=cfg.provider
            ).classes("w-full")
            model = ui.input(
                "Model", value=cfg.model or DEFAULT_MODELS.get(cfg.provider, "")
            ).classes("w-full")

            key_status = ui.label("").classes("text-sm")
            new_key = ui.input("New API key (replaces)", password=True).classes(
                "w-full"
            )

            def _refresh_status() -> None:
                present = has_api_key(state.secrets, provider.value)
                key_status.set_text(f"API key: {'set' if present else 'not set'}")
                key_status.classes(
                    replace="text-sm "
                    + ("text-green-600" if present else "text-gray-500")
                )

            def _on_provider() -> None:
                model.value = DEFAULT_MODELS.get(provider.value, "")
                new_key.value = ""
                _refresh_status()

            provider.on_value_change(lambda _e: _on_provider())
            _refresh_status()

            def save_ai() -> None:
                set_ai_config(
                    AIConfig(
                        enabled=bool(enabled.value),
                        provider=provider.value,
                        model=model.value,
                    )
                )
                if new_key.value:
                    save_api_key(state.secrets, provider.value, new_key.value)
                    new_key.value = ""
                _refresh_status()
                ui.notify("AI settings saved.", type="positive")

            def delete_key() -> None:
                delete_api_key(state.secrets, provider.value)
                _refresh_status()
                ui.notify("API key deleted.", type="info")

            async def test_key() -> None:
                key = new_key.value or get_api_key(state.secrets, provider.value)
                if not key:
                    ui.notify("No API key to test.", type="warning")
                    return
                ui.notify("Contacting the provider…", type="info")
                # A real request to the provider: run it off the UI thread.
                ok = await run.io_bound(test_provider, provider.value, key, model.value)
                ui.notify(
                    "Test succeeded."
                    if ok
                    else "Test failed. Check the key, the model name and the network.",
                    type="positive" if ok else "negative",
                )

            with ui.row().classes("gap-2"):
                ui.button("Save AI", on_click=save_ai).props("color=primary")
                ui.button("Test", on_click=test_key).props("outline")
                ui.button("Delete key", on_click=delete_key).props(
                    "flat color=negative"
                )

        # --- Identity / RLS ------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2").props('id="identity"'):
            ui.label("Identity / Row-Level Security").classes("text-lg font-semibold")
            ui.label(
                "Email passed to PostgreSQL as app.current_user_email for sheets and "
                "forms with row-level security, and used to list your private saved "
                "views. While it is empty, RLS-enabled definitions do not open."
            ).classes("text-xs text-gray-500")
            ui.label(RLS_ROLE_NOTE).classes("text-xs text-amber-700")
            email = ui.input("Current identity (email)", value=get_identity()).classes(
                "w-full"
            )

            def save_identity() -> None:
                set_identity(email.value or "")
                ui.notify(
                    "Identity updated. Reopen any RLS sheet or form that is "
                    "already open.",
                    type="positive",
                )

            ui.button("Save identity", on_click=save_identity).props("outline")

        # --- General -------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label("General").classes("text-lg font-semibold")
            mode = ui.select(
                {"desktop": "Desktop (native)", "web": "Web (127.0.0.1)"},
                label="Preferred startup mode",
                value=get_startup_mode(),
            ).classes("w-full")

            def save_mode() -> None:
                set_startup_mode(mode.value)
                ui.notify("Preference saved.", type="positive")

            ui.button("Save", on_click=save_mode).props("outline")
            ui.label(f"User data folder: {data_dir()}").classes("text-xs text-gray-500")
            ui.label(
                "Holds the metadata store, attachments, snapshots, the log of the "
                "desktop app and, when the system keychain is unavailable, the "
                "encrypted secrets vault. Attachments and snapshots are ordinary "
                "files and are not encrypted."
            ).classes("text-xs text-gray-500")
