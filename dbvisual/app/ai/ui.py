"""AI assistant UI: settings dialog and natural-language to SQL dialog.

Both are opt-in. The generation dialog shows the privacy notice, calls the chosen
provider, validates the result with ``ensure_readonly`` and hands the SQL back for
human review — it is never executed automatically.
"""

from __future__ import annotations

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

_PRIVACY = (
    "When using the AI, the DB structure (table and column names) and the request "
    "text are sent to the chosen cloud provider. Per-token cost is borne by the "
    "user. Feature disabled by default."
)


def ai_settings_dialog() -> None:
    """Configure provider, model, API key and the enabled flag."""
    state = get_state()
    cfg = get_ai_config()

    with ui.dialog() as dialog, ui.card().classes("w-[560px] gap-3"):
        ui.label("AI assistant settings").classes("text-lg font-semibold")
        ui.label(_PRIVACY).classes("text-xs text-amber-700")
        enabled = ui.switch("Enable AI assistant", value=cfg.enabled)
        provider = ui.select(
            PROVIDER_LABELS, label="Provider", value=cfg.provider
        ).classes("w-full")
        model = ui.input(
            "Model", value=cfg.model or DEFAULT_MODELS.get(cfg.provider, "")
        ).classes("w-full")
        api_key = ui.input(
            "API key (secret)",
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
            ui.notify("AI settings saved.", type="positive")

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Save", on_click=save).props("color=primary")
            ui.button("Cancel", on_click=dialog.close).props("flat")
    dialog.open()


def ai_generate_dialog(connection_id: int, on_sql: Callable[[str], None]) -> None:
    """Prompt for a natural-language request and produce a read-only SQL query."""
    state = get_state()
    cfg = get_ai_config()
    if not cfg.enabled:
        ui.notify("AI assistant disabled (AI settings).", type="warning")
        return
    key = get_api_key(state.secrets, cfg.provider)
    if not key:
        ui.notify("No API key configured for the provider.", type="warning")
        return

    with ui.dialog() as dialog, ui.card().classes("w-[560px] gap-3"):
        ui.label("Generate SQL with AI").classes("text-lg font-semibold")
        ui.label(_PRIVACY).classes("text-xs text-amber-700")
        prompt = ui.textarea(
            "Describe in natural language what you want to extract"
        ).classes("w-full")
        preview = ui.label("").classes("text-xs text-red-600")

        async def generate() -> None:
            conn = state.store.get_connection(connection_id)
            if conn is None:
                preview.set_text("Connection not found.")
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

            preview.set_text("Waiting for the provider…")
            try:
                answer = await run.io_bound(ask)
                if answer is None:  # application shutting down
                    return
                sql, dialect = answer
                # Reject anything but a single SELECT before it is shown.
                ensure_readonly(sql, dialect)
            except Exception as exc:
                preview.set_text(f"Error: {exc}")
                return
            on_sql(sql)
            dialog.close()
            ui.notify("SQL generated: review it before running.", type="positive")

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Generate", icon="auto_awesome", on_click=generate).props(
                "color=primary"
            )
            ui.button("Cancel", on_click=dialog.close).props("flat")
    dialog.open()
