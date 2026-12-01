"""Rules every saved definition must satisfy, and their coordinated removal.

The pages, the JSON editor and the REST API all store definitions through the
same checks, so a definition that was accepted can also be opened:

* :func:`parse_specification` validates the JSON shape for its kind.
* :func:`check_definition` validates what the shape cannot express: unique
  output names, references between filters, parameters and columns, a readable
  report query, usable validation rules, and the single master parameter of a
  detail query.

The checks never contact the target database. Whether the named tables and
columns exist is found out when the definition is opened.

Deleting a definition also deletes its saved views and webhooks. Webhook URLs
are secrets held outside the metadata database, so removal is coordinated here
where both stores are available.
"""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel, ValidationError

from dbvisual.app.analysis.model import AnalysisProblem, check_analyses
from dbvisual.app.form_service import FormSpec, layout_rows
from dbvisual.app.master_detail_service import MasterDetailSpec, validate_detail_query
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.app.state import AppState
from dbvisual.app.validation import rule_problems
from dbvisual.app.webhooks import webhook_secret_key
from dbvisual.core.compiler import output_names
from dbvisual.core.queryspec import QuerySpec
from dbvisual.core.readonly import ensure_readonly
from dbvisual.meta.store import MetadataStore

logger = logging.getLogger("dbvisual.definitions")

MODELS: dict[str, type[BaseModel]] = {
    "sheet": SheetSpec,
    "form": FormSpec,
    "report": ReportSpec,
    "master_detail": MasterDetailSpec,
}

KIND_LABELS = {
    "sheet": "sheet",
    "form": "form",
    "report": "report",
    "master_detail": "master-detail",
}

# Route prefix of the page that opens each kind.
KIND_ROUTES = {
    "sheet": "/sheets",
    "form": "/forms",
    "report": "/reports",
    "master_detail": "/master-detail",
}


class DefinitionError(ValueError):
    """A specification is well-formed JSON but cannot work as a definition."""


def parse_specification(kind: str, data: dict[str, Any] | str) -> Any:
    """Build the model for ``kind`` from a dict or JSON text.

    Raises :class:`DefinitionError` naming the first few invalid fields.
    """
    try:
        model = MODELS[kind]
    except KeyError:
        raise DefinitionError(f"Unknown definition kind {kind!r}.") from None
    try:
        if isinstance(data, str):
            return model.model_validate_json(data)
        return model.model_validate(data)
    except ValidationError as exc:
        details = "; ".join(
            f"{'.'.join(str(part) for part in err['loc']) or 'specification'}: "
            f"{err['msg']}"
            for err in exc.errors()[:5]
        )
        raise DefinitionError(f"Invalid {kind} specification. {details}") from None


def _check_query(spec: QuerySpec, where: str, extra_params: set[str] = frozenset()):
    """Validate one query-spec; ``where`` names it in error messages."""
    if not spec.main_table.strip():
        raise DefinitionError(f"{where}: choose a main table.")
    try:
        names = output_names(spec)
    except ValueError as exc:
        raise DefinitionError(f"{where}: {exc}") from None
    related = [rel.table for rel in spec.related]
    if spec.main_table in related or len(set(related)) != len(related):
        raise DefinitionError(
            f"{where}: each related table may be joined once and cannot be the "
            "main table."
        )
    joined = {spec.main_table, *related}
    for ref in [*spec.columns, *(flt.column for flt in spec.filters)]:
        if ref.table not in joined:
            raise DefinitionError(
                f"{where}: column {ref.table}.{ref.name} belongs to a table that "
                "is not part of the query."
            )
    declared = [p.name for p in spec.params]
    if len(set(declared)) != len(declared):
        raise DefinitionError(f"{where}: parameter names must be unique.")
    known = set(declared) | set(extra_params)
    for flt in spec.filters:
        if flt.param not in known:
            raise DefinitionError(
                f"{where}: the filter on {flt.column.name} uses the undeclared "
                f"parameter {flt.param!r}."
            )
    return names


def _require_fields(fields: list[str], names: list[str], what: str) -> None:
    unknown = [f for f in fields if f not in names]
    if unknown:
        raise DefinitionError(
            f"{what} refers to unknown field(s): {', '.join(unknown)}."
        )


def _check_sheet(model: SheetSpec) -> None:
    names = _check_query(model.spec, "Query")
    _require_fields(model.attachment_fields, names, "attachment_fields")
    _require_fields(list(model.rules), [*names, *model.formulas], "rules")
    _require_fields(list(model.totals), [*names, *model.formulas], "totals")
    for field, rule in model.rules.items():
        for problem in rule_problems(rule):
            raise DefinitionError(f"Rule for {field}: {problem}")
    _check_analyses(model.analyses, [*names, *model.formulas])


def _check_analyses(analyses: list, source_fields: list[str] | None) -> None:
    try:
        check_analyses(analyses, source_fields)
    except AnalysisProblem as exc:
        raise DefinitionError(str(exc)) from None


def _check_form(model: FormSpec) -> None:
    names = _check_query(model.spec, "Query")
    configured = [fc.field for fc in model.fields]
    _require_fields(configured, names, "fields")
    if len(set(configured)) != len(configured):
        raise DefinitionError("Each form field may be configured once.")
    for fc in model.fields:
        for problem in rule_problems(fc.rule):
            raise DefinitionError(f"Rule for {fc.field}: {problem}")
    if any(sum(f.width for f in row) > 12 for row in layout_rows(model.fields)):
        raise DefinitionError("A form row is wider than 12 columns.")
    for rule in model.submit_rules:
        _require_fields(rule.fields, names, "A submit rule")
        if rule.kind == "expression" and not (rule.expression or "").strip():
            raise DefinitionError("An expression submit rule needs an expression.")
    for form_rule in model.form_rules:
        _require_fields([form_rule.when_field, form_rule.target], names, "A form rule")


def _check_report(model: ReportSpec, store: MetadataStore) -> None:
    names = [p.name for p in model.params]
    if len(set(names)) != len(names):
        raise DefinitionError("Report parameter names must be unique.")
    if model.source == "custom":
        if not (model.custom_sql or "").strip():
            raise DefinitionError("A custom report needs its SQL query.")
        connection = store.get_connection(model.connection_id) or {}
        dialect = connection.get("dialect")
        try:
            # SQLCipher is SQLite with an encrypted file: same SQL grammar.
            ensure_readonly(
                model.custom_sql, "sqlite" if dialect == "sqlcipher" else dialect
            )
        except ValueError as exc:
            raise DefinitionError(str(exc)) from None
        # The result columns of custom SQL are known only when it runs.
        _check_analyses(model.analyses, None)
        return
    if model.spec is None:
        raise DefinitionError("A query-builder report needs its query.")
    fields = _check_query(model.spec, "Query", extra_params=set(names))
    _check_analyses(model.analyses, fields)


def _check_master_detail(model: MasterDetailSpec) -> None:
    _check_query(model.master_spec, "Master query")
    for index, detail in enumerate(model.details, 1):
        where = f"Detail {index}"
        _check_query(detail.spec, where)
        try:
            validate_detail_query(detail)
        except ValueError as exc:
            raise DefinitionError(f"{where}: {exc}") from None
        if not any(
            flt.param == detail.param_name
            and flt.op == "eq"
            and flt.column.table == detail.spec.main_table
            and flt.column.name == detail.fk_column
            for flt in detail.spec.filters
        ):
            raise DefinitionError(
                f"{where}: its parameter must filter the foreign key "
                f"{detail.fk_column} with 'eq'."
            )


def check_definition(kind: str, model: Any, store: MetadataStore) -> None:
    """Raise :class:`DefinitionError` unless ``model`` can be opened and used."""
    if store.get_connection(model.connection_id) is None:
        raise DefinitionError("Choose an existing local connection.")
    if kind == "sheet":
        _check_sheet(model)
    elif kind == "form":
        _check_form(model)
    elif kind == "report":
        _check_report(model, store)
    elif kind == "master_detail":
        _check_master_detail(model)


def validated_json(kind: str, data: dict[str, Any] | str, store: MetadataStore) -> str:
    """Parse, check and return the normalized JSON to store for a definition."""
    model = parse_specification(kind, data)
    check_definition(kind, model, store)
    return model.model_dump_json()


# -- removal ----------------------------------------------------------------


def dependents(store: MetadataStore, definition_id: int) -> tuple[int, int]:
    """Return ``(saved views, webhooks)`` that go away with a definition."""
    return store.count_views(definition_id), len(store.list_webhooks(definition_id))


def _forget_webhook_urls(state: AppState, webhook_ids: list[int]) -> None:
    """Remove webhook URL secrets; a failure is logged, not raised.

    The metadata rows are already gone, so an unreachable keyring leaves only an
    unused secret behind, which is harmless and must not undo the deletion.
    """
    for webhook_id in webhook_ids:
        try:
            state.secrets.delete_secret(webhook_secret_key(webhook_id))
        except Exception:
            logger.exception(
                "Could not remove the stored URL of webhook %s", webhook_id
            )


def delete_definition(state: AppState, definition_id: int) -> bool:
    """Delete a definition, its views, its webhooks and their stored URLs."""
    webhook_ids = [w["id"] for w in state.store.list_webhooks(definition_id)]
    removed = state.store.delete_definition(definition_id) > 0
    if removed:
        _forget_webhook_urls(state, webhook_ids)
    return removed


def delete_definition_if_current(state: AppState, row: dict[str, Any]) -> bool:
    """Like :func:`delete_definition`, but only if ``row`` is still unchanged."""
    webhook_ids = [w["id"] for w in state.store.list_webhooks(row["id"])]
    removed = state.store.change_definition_if_current(row)
    if removed:
        _forget_webhook_urls(state, webhook_ids)
    return removed


def delete_application(state: AppState, app_id: int) -> bool:
    """Delete an application with all its definitions and the REST token."""
    from dbvisual.app.rest_api import token_key

    webhook_ids = [
        w["id"]
        for definition in state.store.list_definitions(app_id)
        for w in state.store.list_webhooks(definition["id"])
    ]
    removed = state.store.delete_application(app_id) > 0
    if removed:
        _forget_webhook_urls(state, webhook_ids)
        try:
            state.secrets.delete_secret(token_key(app_id))
        except Exception:
            logger.exception(
                "Could not remove the REST token of application %s", app_id
            )
    return removed
