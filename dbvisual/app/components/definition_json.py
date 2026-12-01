"""Edit a definition's full specification as JSON.

The builders cover the common path (tables, columns, joins, filters, layout).
Everything else a definition can hold (validation rules, dropdown value
sources, defaults, submit and form rules, attachment fields, formulas, totals,
report parameters) is edited here, with the same checks as the REST API.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from nicegui import ui

from dbvisual.app.definitions import KIND_LABELS, DefinitionError, validated_json
from dbvisual.app.state import get_state


def edit_definition_json(
    definition: dict[str, Any], on_saved: Callable[[], None]
) -> None:
    """Open the JSON editor for ``definition``; call ``on_saved`` after a save."""
    store = get_state().store
    current = store.get_definition(definition["id"])
    if current is None:
        ui.notify("This definition no longer exists.", type="warning")
        return
    kind = KIND_LABELS.get(current["kind"], current["kind"])
    pretty = json.dumps(json.loads(current["queryspec_json"]), indent=2)

    with ui.dialog() as dialog, ui.card().classes("w-[820px] max-w-full gap-3"):
        ui.label(f"Definition of {kind} “{current['name']}”").classes(
            "text-lg font-semibold"
        )
        ui.label(
            "Advanced settings are edited as JSON and checked before saving. "
            "The field reference is in Help → Definition reference."
        ).classes("text-sm text-gray-600")
        editor = (
            ui.textarea(value=pretty)
            .props("outlined autogrow spellcheck=false input-class=font-mono")
            .classes("w-full max-h-[60vh] overflow-auto")
        )
        problem = ui.label("").props('role="status"').classes("text-sm text-red-700")

        def save() -> None:
            try:
                data = json.loads(editor.value or "")
            except ValueError as exc:
                problem.set_text(f"This is not valid JSON: {exc}")
                return
            if not isinstance(data, dict):
                problem.set_text("The specification must be a JSON object.")
                return
            try:
                spec_json = validated_json(current["kind"], data, store)
            except DefinitionError as exc:
                problem.set_text(str(exc))
                return
            if not store.replace_definition_spec(
                current["id"], current["queryspec_json"], spec_json
            ):
                problem.set_text(
                    "The definition was changed elsewhere. Close this dialog and "
                    "open it again to see the current version."
                )
                return
            dialog.close()
            ui.notify("Definition saved.", type="positive")
            on_saved()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            ui.button("Check and save", on_click=save).props("color=primary")
    dialog.open()
