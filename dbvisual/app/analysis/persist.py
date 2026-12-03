"""Save an analysis into its Sheet or Report definition, and remove it.

The definition is read again at save time and written back only if it has not
changed in between (the store's conditional update), so an analysis saved from a
panel never overwrites a query or layout change made meanwhile in another
window. Only settings are written: no rows, nothing from the target database.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

from typing import Any

from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.definitions import MODELS, DefinitionError, validated_json
from dbvisual.app.state import AppState


def _rewrite(state: AppState, definition: dict[str, Any], change) -> str | None:
    """Apply ``change(list of analyses)`` to the stored definition.

    Returns an error text, or ``None`` after a successful conditional write.
    ``definition`` (the editor's copy of the row) is updated in place so the
    editor's later conditional writes still match what is stored.
    """
    current = state.store.get_definition(definition["id"])
    if current is None:
        return tr("definition_json.this_definition_no_longer_exists_31fbce")
    model = MODELS[current["kind"]].model_validate_json(current["queryspec_json"])
    model.analyses = change(list(model.analyses))
    try:
        new_json = validated_json(
            current["kind"], model.model_dump(mode="json"), state.store
        )
    except DefinitionError as exc:
        return str(exc)
    if not state.store.replace_definition_spec(
        current["id"], current["queryspec_json"], new_json
    ):
        return tr("persist.7b2c0efb29ae")
    definition["queryspec_json"] = new_json
    return None


def save_analysis(
    state: AppState, definition: dict[str, Any], analysis: AnalysisSpec
) -> str | None:
    """Add ``analysis`` to its definition, or replace the one with the same id."""

    def change(analyses: list[AnalysisSpec]) -> list[AnalysisSpec]:
        copy = analysis.model_copy(deep=True)
        for index, existing in enumerate(analyses):
            if existing.id == copy.id:
                analyses[index] = copy
                return analyses
        return [*analyses, copy]

    return _rewrite(state, definition, change)


def delete_analysis(
    state: AppState, definition: dict[str, Any], analysis_id: str
) -> str | None:
    """Remove the analysis with ``analysis_id`` from its definition."""
    return _rewrite(
        state, definition, lambda analyses: [a for a in analyses if a.id != analysis_id]
    )


def saved_analyses(state: AppState, definition_id: int) -> list[AnalysisSpec]:
    """The analyses currently stored with a definition (empty if it is gone)."""
    current = state.store.get_definition(definition_id)
    if current is None or current["kind"] not in ("sheet", "report"):
        return []
    model = MODELS[current["kind"]].model_validate_json(current["queryspec_json"])
    return list(model.analyses)
