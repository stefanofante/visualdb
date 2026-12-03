"""Centralized Settings page (single source of truth for app configuration).

Orchestrates the existing modules — it does not reimplement them:
* AI: ``app/ai/settings`` + ``meta/secrets`` (API keys under ``ai:<provider>``).
* Identity / RLS: ``app/identity``.
* General: ``app/app_settings`` (startup mode) + the user data directory path.

Secrets are never shown in clear text: API keys display as *set / not set*.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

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
        ui.label(tr("settings.settings_c7f73b")).classes("text-2xl font-bold")
        from dbvisual.app.localization import selector

        with ui.card().classes("w-full max-w-3xl gap-2"):
            selector()

        from dbvisual.app.appearance import change
        from dbvisual.app.app_settings import get_appearance

        appearance = get_appearance()
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("settings.appearance_41def7")).classes("text-lg font-semibold")
            ui.select(
                {
                    "compact": tr("settings.compact_1df39a"),
                    "standard": tr("settings.standard_2dfa66"),
                    "large": tr("settings.large_738fd1"),
                },
                label=tr("settings.display_density_a1b8d0"),
                value=appearance["display_density"],
                on_change=lambda e: change("display_density", e.value),
            ).classes("w-full")
            ui.select(
                {
                    "system": tr("common.system"),
                    "light": tr("settings.light_a36ef8"),
                    "dark": tr("settings.dark_ae1ef0"),
                },
                label=tr("settings.theme_a797e3"),
                value=appearance["theme"],
                on_change=lambda e: change("theme", e.value),
            ).classes("w-full")
            ui.label(
                tr(
                    "settings.applied_immediately_and_saved_automatically_system_foll_f2014c"
                )
            ).classes("text-sm")

        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("settings.local_rest_api_1461d0")).classes(
                "text-lg font-semibold"
            )
            apps = {r["id"]: r["name"] for r in state.store.list_applications()}
            selector = ui.select(apps, label=tr("common.application_b291be")).classes(
                "w-full"
            )
            ui.label(tr("settings.issue_a_token_to_export_and_manage_7c91d0")).classes(
                "text-sm"
            )
            if not apps:
                ui.label(
                    tr("settings.there_are_no_applications_yet_create_a_845175")
                ).classes("text-sm text-gray-500")

            def manage(revoke=False):
                app_id = selector.value
                if app_id is None:
                    ui.notify(tr("settings.choose_an_application_127a78"))
                    return
                if revoke:
                    state.secrets.delete_secret(token_key(app_id))
                    ui.notify(tr("settings.token_revoked_868e4b"))
                    return
                token = issue_token(app_id)
                with ui.dialog().props("persistent") as dialog, ui.card():
                    ui.label(
                        tr(
                            "settings.copy_this_token_now_issuing_another_replaces_200885"
                        )
                    )
                    ui.label(tr("settings.application_id_app_id_7e651f", app_id=app_id))
                    ui.input(tr("settings.bearer_token_ffa64b"), value=token).props(
                        "readonly"
                    ).classes("w-96 max-w-full")
                    ui.button(tr("analysis_view.close_bbfa77"), on_click=dialog.close)
                dialog.open()

            with ui.row():
                ui.button(
                    tr("settings.issue_or_rotate_token_732843"),
                    on_click=lambda: manage(),
                )
                ui.button(
                    tr("settings.revoke_token_9b8466"), on_click=lambda: manage(True)
                ).props("flat")
        # --- AI ------------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("settings.ai_assistant_fc7ba3")).classes(
                "text-lg font-semibold"
            )
            ui.label(tr("settings.off_by_default_when_using_the_ai_9a61c9")).classes(
                "text-xs text-amber-700"
            )
            cfg = get_ai_config()
            enabled = ui.switch(tr("settings.enable_ai_ab9d30"), value=cfg.enabled)
            provider = ui.select(
                PROVIDER_LABELS, label=tr("ui.provider_7ceee3"), value=cfg.provider
            ).classes("w-full")
            model = ui.input(
                tr("ui.model_68c2cc"),
                value=cfg.model or DEFAULT_MODELS.get(cfg.provider, ""),
            ).classes("w-full")

            key_status = ui.label("").classes("text-sm")
            new_key = ui.input(
                tr("settings.new_api_key_replaces_9b2f74"), password=True
            ).classes("w-full")

            def _refresh_status() -> None:
                present = has_api_key(state.secrets, provider.value)
                key_status.set_text(
                    tr(
                        "settings.api_key_set_if_present_else_not_33d20c",
                        set_if_present_else_not_set="set" if present else "not set",
                    )
                )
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
                ui.notify(tr("ui.ai_settings_saved_5c3128"), type="positive")

            def delete_key() -> None:
                delete_api_key(state.secrets, provider.value)
                _refresh_status()
                ui.notify(tr("settings.api_key_deleted_6061eb"), type="info")

            async def test_key() -> None:
                key = new_key.value or get_api_key(state.secrets, provider.value)
                if not key:
                    ui.notify(tr("settings.no_api_key_to_test_37268c"), type="warning")
                    return
                ui.notify(tr("settings.contacting_the_provider_8f3796"), type="info")
                # A real request to the provider: run it off the UI thread.
                ok = await run.io_bound(test_provider, provider.value, key, model.value)
                ui.notify(
                    tr("settings.2f4c1a5f30e5") if ok else tr("settings.0d628264d9f7"),
                    type="positive" if ok else "negative",
                )

            with ui.row().classes("gap-2"):
                ui.button(tr("settings.save_ai_28a600"), on_click=save_ai).props(
                    "color=primary"
                )
                ui.button(tr("webhooks_ui.test_640ab2"), on_click=test_key).props(
                    "outline"
                )
                ui.button(tr("settings.delete_key_999306"), on_click=delete_key).props(
                    "flat color=negative"
                )

        # --- Identity / RLS ------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2").props('id="identity"'):
            ui.label(tr("forms.identity_row_level_security_7c31ff")).classes(
                "text-lg font-semibold"
            )
            ui.label(
                tr("settings.email_passed_to_postgresql_as_app_current_5210b0")
            ).classes("text-xs text-gray-500")
            ui.label(RLS_ROLE_NOTE).classes("text-xs text-amber-700")
            email = ui.input(
                tr("settings.current_identity_email_916d7f"), value=get_identity()
            ).classes("w-full")

            def save_identity() -> None:
                set_identity(email.value or "")
                ui.notify(
                    tr("settings.identity_updated_reopen_any_rls_sheet_or_c0a4de"),
                    type="positive",
                )

            ui.button(
                tr("settings.save_identity_b6a311"), on_click=save_identity
            ).props("outline")

        # --- General -------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("settings.general_9239ee")).classes("text-lg font-semibold")
            mode = ui.select(
                {
                    "desktop": tr("settings.desktop_native_80f1ca"),
                    "web": tr("settings.web_127_0_0_1_223f71"),
                },
                label=tr("settings.preferred_startup_mode_183c7b"),
                value=get_startup_mode(),
            ).classes("w-full")

            def save_mode() -> None:
                set_startup_mode(mode.value)
                ui.notify(tr("settings.preference_saved_d6ceea"), type="positive")

            ui.button(tr("common.save"), on_click=save_mode).props("outline")
            ui.label(
                tr("settings.user_data_folder_data_dir_1b1d5a", data_dir=data_dir())
            ).classes("text-xs text-gray-500")
            ui.label(
                tr("settings.holds_the_metadata_store_attachments_snapshots_the_0ed21b")
            ).classes("text-xs text-gray-500")
