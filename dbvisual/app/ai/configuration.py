"""Shared configuration for Settings, shortcuts and the workspace assistant."""

from __future__ import annotations

from nicegui import ui
import asyncio
from dbvisual.app.ai.account import Account, ACCOUNT, DESTINATION

from dbvisual.app.ai.provider import DEFAULT_MODELS, PROVIDER_LABELS
from dbvisual.app.ai.settings import (
    AIConfig,
    get_ai_config,
    set_ai_config,
    get_api_key,
    save_api_key,
    delete_api_key,
)
from dbvisual.app.ai import transport
from dbvisual.app.state import get_state
from dbvisual.i18n import t


def configuration(done=None):
    secrets = get_state().secrets
    original = get_ai_config()
    tested = original.tested
    generation = 0
    login_task = None

    def current():
        return AIConfig(
            bool(enabled.value),
            provider.value,
            (model.value or "").strip(),
            address.value.strip() if provider.value in transport.ENDPOINTS else "",
            tested,
        )

    def credentials(cfg):
        if cfg.provider == ACCOUNT:
            return ""
        stored = get_api_key(secrets, transport.scope(cfg))
        return "" if remove.value else replacement.value.strip() or stored or ""

    def display(text):
        if not status.is_deleted:
            status.set_text(text)

    def check():
        cfg = current()
        address.set_visibility(cfg.provider in transport.ENDPOINTS)
        account = cfg.provider == ACCOUNT
        account_controls.set_visibility(account)
        for control in (replacement, stored):
            control.set_visibility(not account)
        remove.set_visibility(False)
        if account:
            destination.set_text(DESTINATION)
        elif cfg.provider in transport.ENDPOINTS:
            destination.set_text(cfg.endpoint)
        else:
            destination.set_text(
                transport.get_provider(cfg.provider, "", cfg.model).build_request(
                    "", {}
                )[0]
            )
        present = False
        try:
            present = cfg.provider != ACCOUNT and bool(
                get_api_key(secrets, transport.scope(cfg))
            )
            message = t("common.ready") if tested else t("workspace.ai_untested")
            if not cfg.enabled:
                message = t("workspace.ai_disabled")
            elif not cfg.model:
                message = t("workspace.ai_model")
            elif (
                cfg.provider != ACCOUNT
                and cfg.provider not in transport.ENDPOINTS
                and not credentials(cfg)
            ):
                message = t("workspace.ai_key")
        except transport.ProviderError as exc:
            message = str(exc)
        stored.set_text(t("workspace.ai_saved" if present else "workspace.ai_empty"))
        remove.set_visibility(present)
        replacement.set_enabled(not remove.value)
        display(message)

    def change():
        nonlocal tested, generation
        generation += 1
        tested = False
        check()

    def destination_changed():
        replacement.set_value("")
        remove.set_value(False)
        choices.set_visibility(False)
        change()

    def select_provider():
        address.set_value(transport.ENDPOINTS.get(provider.value, ""))
        model.set_value(DEFAULT_MODELS[provider.value])
        destination_changed()

    async def probe(listing=False):
        nonlocal tested
        rev = generation
        cfg = current()
        if not listing:
            tested = False
        probe_button.disable()
        list_button.disable()
        display(t("workspace.ai_testing"))
        try:
            key = credentials(cfg)
            if listing:
                values = await transport.available_models(cfg, key)
                if rev == generation and not choices.is_deleted:
                    choices.set_options(values, value=None)
                    choices.set_visibility(bool(values))
                    check()
                    if not values:
                        display(t("workspace.ai_model"))
                return
            prepared = transport.request(cfg, key, "Reply only with OK.", "OK")
            await transport.send(cfg, prepared)
            if rev == generation and not status.is_deleted:
                tested = True
                check()
        except transport.ProviderError as exc:
            if rev == generation:
                display(str(exc))
        finally:
            if not probe_button.is_deleted:
                probe_button.enable()
                list_button.enable()

    async def manage(action):
        nonlocal tested, login_task
        rev = generation
        if action != "read":
            tested = False
        for control in account_buttons:
            control.disable()
        account_text.set_text(t("workspace.ai_testing"))
        login_task = asyncio.current_task()

        abort.set_visibility(action == "login")
        try:
            async with Account() as client:
                if action == "login":
                    await client.login(lambda url: ui.navigate.to(url, new_tab=True))
                elif action == "logout":
                    await client.call("account/logout")
                    choices.set_visibility(False)
                    model.set_value("")
                    if get_ai_config().provider == ACCOUNT:
                        set_ai_config(AIConfig(False, ACCOUNT))
                account = await client.account()
                message = str(t("workspace.ai_signed_out"))
                if account:
                    message = "ChatGPT · " + str(
                        account.get("planType") or t("common.ready")
                    )
                    try:
                        limits = (await client.call("account/rateLimits/read")).get(
                            "rateLimits"
                        ) or {}
                        for period in ("primary", "secondary"):
                            window = limits.get(period)
                            if window:
                                message += f" · {int(window['usedPercent'])}% / {window.get('windowDurationMins', '?')} min"
                    except transport.ProviderError:
                        message += " · " + str(t("workspace.ai_quota_unknown"))
                if rev == generation or action == "logout":
                    account_text.set_text(message)
        except asyncio.CancelledError:
            if not account_text.is_deleted:
                account_text.set_text(t("workspace.ai_signed_out"))
        except (transport.ProviderError, KeyError, OSError, TimeoutError) as exc:
            if not account_text.is_deleted:
                account_text.set_text(
                    str(exc)
                    if isinstance(exc, transport.ProviderError)
                    else t("workspace.ai_account_failed")
                )
        finally:
            login_task = None
            if not account_buttons.is_deleted:
                for control in account_buttons:
                    control.enable()
                abort.set_visibility(False)
                check()

    def save():
        cfg = current()
        try:
            if remove.value:
                cfg.enabled = False
                cfg.tested = False
            if cfg.enabled or replacement.value or remove.value:
                key = transport.scope(cfg)
                if cfg.enabled:
                    transport.request(cfg, credentials(cfg), "OK", "OK")
                if remove.value:
                    delete_api_key(secrets, key)
                elif replacement.value.strip():
                    save_api_key(secrets, key, replacement.value.strip())
            set_ai_config(cfg)
        except transport.ProviderError as exc:
            display(str(exc))
            return
        except Exception:
            display(t("workspace.ai_key"))
            return
        replacement.value = ""
        ui.notify(t("ui.ai_settings_saved_5c3128"))
        if done:
            done()
        else:
            remove.value = False
            check()

    ui.label(t("workspace.ai_title")).classes("font-semibold")
    enabled = ui.switch(t("workspace.ai_enabled"), value=original.enabled)
    provider = ui.select(
        PROVIDER_LABELS, value=original.provider, label=t("ui.provider_7ceee3")
    ).classes("w-full")
    with (
        ui.column()
        .classes("w-full gap-1")
        .props("data-testid=account") as account_controls
    ):
        ui.label(t("workspace.ai_account_note")).classes("text-xs")
        with ui.row().classes("gap-1") as account_buttons:
            ui.button("Sign in with ChatGPT", on_click=lambda: manage("login")).props(
                "dense no-caps"
            )
            ui.button(t("workspace.ai_account"), on_click=lambda: manage("read")).props(
                "dense flat no-caps data-testid=account-status"
            )
            ui.button(
                t("workspace.ai_logout"), on_click=lambda: manage("logout")
            ).props("dense flat no-caps")
        account_text = ui.label().props("role=status").classes("text-sm")
        abort = ui.button(
            t("common.cancel"),
            on_click=lambda: login_task.cancel() if login_task else None,
        ).props("flat dense")
        abort.set_visibility(False)
    address = ui.input("URL", value=original.endpoint).classes("w-full")
    destination = ui.label().classes("text-xs break-all")
    model = ui.input(t("ui.model_68c2cc"), value=original.model).classes("w-full")
    choices = ui.select(
        [],
        label=t("workspace.ai_models"),
        on_change=lambda e: model.set_value(e.value) if e.value else None,
    ).classes("w-full")
    choices.set_visibility(False)
    replacement = (
        ui.input(t("ui.api_key_secret_1131ee"), password=True)
        .props("autocomplete=new-password")
        .classes("w-full")
    )
    stored = ui.label().classes("text-xs")
    remove = ui.checkbox(t("settings.delete_key_999306"))
    ui.label(t("workspace.ai_cost")).classes("text-xs")
    status = (
        ui.label().props("role=status data-testid=ai-status").classes("font-semibold")
    )
    with ui.row().classes("gap-1"):
        list_button = ui.button(
            t("workspace.ai_models"), on_click=lambda: probe(True)
        ).props("flat dense no-caps")
        probe_button = ui.button(
            t("workspace.ai_test"), on_click=lambda: probe()
        ).props("outline dense no-caps")
    with ui.row().classes("gap-1"):
        ui.button(t("common.save"), icon="save", on_click=save).props(
            "dense no-caps data-testid=ai-save"
        )
        if done:
            ui.button(t("common.cancel"), on_click=done).props("flat dense no-caps")
    provider.on_value_change(select_provider)
    address.on_value_change(destination_changed)
    for widget in (model, enabled, replacement, remove):
        widget.on_value_change(change)
    check()


def ai_settings_dialog():
    with ui.dialog() as dialog, ui.card().classes("w-[470px] max-w-full gap-2"):
        configuration(dialog.close)
    dialog.open()
