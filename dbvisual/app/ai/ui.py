"""AI assistant UI: settings dialog and natural-language to SQL dialog.

Both are opt-in. The generation dialog shows the privacy notice, calls the chosen
provider, validates the result with ``ensure_readonly`` and hands the SQL back for
human review — it is never executed automatically.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from collections.abc import Callable

from nicegui import run, ui

from dbvisual.app.ai.provider import (
    DEFAULT_MODELS,
    PROVIDER_LABELS,
    get_provider,
)
from dbvisual.app.ai.settings import (
    AIConfig,
    get_ai_config,
    get_api_key,
    save_api_key,
    set_ai_config,
)
from dbvisual.app.report_service import ensure_readonly
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.core.introspect import get_columns, list_tables

_PRIVACY = tr("ui.712bd9aac02a")


def ai_settings_dialog() -> None:
    """Configure provider, model, API key and the enabled flag."""
    state = get_state()
    cfg = get_ai_config()

    with ui.dialog() as dialog, ui.card().classes("w-[560px] gap-3"):
        ui.label(tr("ui.ai_assistant_settings_527142")).classes("text-lg font-semibold")
        ui.label(_PRIVACY).classes("text-xs text-amber-700")
        enabled = ui.switch(tr("ui.enable_ai_assistant_56b573"), value=cfg.enabled)
        provider = ui.select(
            PROVIDER_LABELS, label=tr("ui.provider_7ceee3"), value=cfg.provider
        ).classes("w-full")
        model = ui.input(
            tr("ui.model_68c2cc"),
            value=cfg.model or DEFAULT_MODELS.get(cfg.provider, ""),
        ).classes("w-full")
        api_key = ui.input(
            tr("ui.api_key_secret_1131ee"),
            value=get_api_key(state.secrets, cfg.provider) or "",
            password=True,
        ).classes("w-full")

        def _on_provider() -> None:
            model.value = DEFAULT_MODELS.get(provider.value, "")
            api_key.value = get_api_key(state.secrets, provider.value) or ""

        provider.on_value_change(lambda _e: _on_provider())

        def save() -> None:
            set_ai_config(
                AIConfig(
                    enabled=bool(enabled.value),
                    provider=provider.value,
                    model=model.value,
                )
            )
            if api_key.value:
                save_api_key(state.secrets, provider.value, api_key.value)
            dialog.close()
            ui.notify(tr("ui.ai_settings_saved_5c3128"), type="positive")

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.save"), on_click=save).props("color=primary")
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
    dialog.open()


def ai_generate_dialog(connection_id: int, on_sql: Callable[[str], None]) -> None:
    """Prompt for a natural-language request and produce a read-only SQL query."""
    state = get_state()
    cfg = get_ai_config()
    if not cfg.enabled:
        ui.notify(tr("ui.ai_assistant_disabled_ai_settings_f2ef0b"), type="warning")
        return
    key = get_api_key(state.secrets, cfg.provider)
    if not key:
        ui.notify(
            tr("ui.no_api_key_configured_for_the_provider_5fd210"), type="warning"
        )
        return

    with ui.dialog() as dialog, ui.card().classes("w-[560px] gap-3"):
        ui.label(tr("ui.generate_sql_with_ai_94984b")).classes("text-lg font-semibold")
        ui.label(_PRIVACY).classes("text-xs text-amber-700")
        prompt = ui.textarea(
            tr("ui.describe_in_natural_language_what_you_want_c09f30")
        ).classes("w-full")
        preview = ui.label("").classes("text-xs text-red-600")

        async def generate() -> None:
            conn = state.store.get_connection(connection_id)
            if conn is None:
                preview.set_text(tr("ui.connection_not_found_989377"))
                return

            def ask() -> tuple[str, str]:
                """Reflect the schema and call the provider (worker thread)."""
                engine, metadata = resolve_saved_engine(conn, state.secrets)
                schema = {
                    t: [c.name for c in get_columns(metadata, t)]
                    for t in list_tables(metadata)
                }
                provider = get_provider(cfg.provider, key, cfg.model)
                return provider.generate_sql(prompt.value or "", schema), (
                    engine.dialect.name
                )

            preview.set_text(tr("ui.waiting_for_the_provider_199a5b"))
            try:
                answer = await run.io_bound(ask)
                if answer is None:  # application shutting down
                    return
                sql, dialect = answer
                # Reject anything but a single SELECT before it is shown.
                ensure_readonly(sql, dialect)
            except Exception as exc:
                preview.set_text(tr("ui.error_exc_ffab91", exc=exc))
                return
            on_sql(sql)
            dialog.close()
            ui.notify(
                tr("ui.sql_generated_review_it_before_running_a38cac"), type="positive"
            )

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(
                tr("ui.generate_fc45f9"), icon="auto_awesome", on_click=generate
            ).props("color=primary")
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
    dialog.open()
