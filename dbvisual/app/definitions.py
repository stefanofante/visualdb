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

from dbvisual.i18n import t as tr
from dbvisual.i18n import source_text, validation_message, join_text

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
    "sheet": tr("sheets.sheet_542ebc"),
    "form": tr("forms.form_d00b39"),
    "report": tr("reports.report_a27297"),
    "master_detail": tr("definitions.0cbe62385195"),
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
        raise DefinitionError(
            tr("definitions.unknown_definition_kind_kind_r_a8a2b8", kind=kind)
        ) from None
    try:
        if isinstance(data, str):
            return model.model_validate_json(data)
        return model.model_validate(data)
    except ValidationError as exc:
        details = join_text(
            "; ",
            (
                (".".join(str(part) for part in err["loc"]) or "specification")
                + ": "
                + validation_message(err)
                for err in exc.errors()[:5]
            ),
        )
        raise DefinitionError(
            tr(
                "definitions.invalid_kind_specification_details_a8ac11",
                kind=kind,
                details=details,
            )
        ) from None


def _check_query(spec: QuerySpec, where: str, extra_params: set[str] = frozenset()):
    """Validate one query-spec; ``where`` names it in error messages."""
    if not spec.main_table.strip():
        raise DefinitionError(
            tr("definitions.where_choose_a_main_table_ac52e1", where=where)
        )
    try:
        names = output_names(spec)
    except ValueError as exc:
        raise DefinitionError(f"{where}: {exc}") from None
    related = [rel.table for rel in spec.related]
    if spec.main_table in related or len(set(related)) != len(related):
        raise DefinitionError(
            tr("definitions.where_each_related_table_may_be_joined_abef0f", where=where)
        )
    joined = {spec.main_table, *related}
    for ref in [*spec.columns, *(flt.column for flt in spec.filters)]:
        if ref.table not in joined:
            raise DefinitionError(
                tr(
                    "definitions.where_column_ref_table_ref_name_belongs_7c08b4",
                    where=where,
                    ref_table=ref.table,
                    ref_name=ref.name,
                )
            )
    declared = [p.name for p in spec.params]
    if len(set(declared)) != len(declared):
        raise DefinitionError(
            tr("definitions.where_parameter_names_must_be_unique_a91150", where=where)
        )
    known = set(declared) | set(extra_params)
    for flt in spec.filters:
        if flt.param not in known:
            raise DefinitionError(
                tr(
                    "definitions.where_the_filter_on_flt_column_name_7eeee4",
                    where=where,
                    flt_column_name=flt.column.name,
                    flt_param=flt.param,
                )
            )
    return names


def _require_fields(fields: list[str], names: list[str], what: str) -> None:
    unknown = [f for f in fields if f not in names]
    if unknown:
        raise DefinitionError(
            tr(
                "definitions.what_refers_to_unknown_field_s_join_b25b6f",
                what=what,
                join_unknown=", ".join(unknown),
            )
        )


def _check_sheet(model: SheetSpec) -> None:
    names = _check_query(model.spec, "Query")
    for alias,ref in model.bindings.items():
        if not alias.isidentifier() or alias in names or alias in model.formulas or ref.kind!="scalar":
            raise DefinitionError(tr("workspace.output_type"))
    for cross in model.submit_rules:
        _require_fields(cross.fields,names,"submit_rules")
        if cross.kind=="expression":
            from dbvisual.app.formula import validate_expression,names_used
            try:
                validate_expression(cross.expression or "")
                _require_fields(list(names_used(cross.expression or "")),names,"submit_rules")
            except ValueError as exc:
                raise DefinitionError(str(exc)) from None
    _require_fields(model.attachment_fields, names, "attachment_fields")
    _require_fields(list(model.rules), [*names, *model.formulas], "rules")
    _require_fields(list(model.totals), [*names, *model.formulas], "totals")
    for field, rule in model.rules.items():
        for problem in rule_problems(rule):
            raise DefinitionError(
                tr(
                    "definitions.rule_for_field_problem_0a6d6c",
                    field=field,
                    problem=problem,
                )
            )
    _check_analyses(model.analyses, [*names, *model.formulas])


def _check_analyses(analyses: list, source_fields: list[str] | None) -> None:
    try:
        check_analyses(analyses, source_fields)
    except AnalysisProblem as exc:
        raise DefinitionError(str(exc)) from None


def _check_form(model: FormSpec, store: MetadataStore) -> None:
    names = _check_query(model.spec, "Query")
    _check_analyses(model.analyses, names)
    configured = [fc.field for fc in model.fields]
    _require_fields(configured, names, "fields")
    if len(set(configured)) != len(configured):
        raise DefinitionError(
            tr("definitions.each_form_field_may_be_configured_once_71d8d4")
        )
    for fc in model.fields:
        for problem in rule_problems(fc.rule):
            raise DefinitionError(
                tr(
                    "definitions.rule_for_fc_field_problem_8eda1e",
                    fc_field=fc.field,
                    problem=problem,
                )
            )
    if model.layout is None and any(
        sum(f.width for f in row) > 12 for row in layout_rows(model.fields)
    ):
        raise DefinitionError(tr("definitions.a_form_row_is_wider_than_12_0b3458"))
    _require_fields(
        [e.field for e in model.layout or [] if e.kind == "field"], names, "layout"
    )
    for element in model.layout or []:
        if element.kind not in {"summary", "table", "chart"}:
            continue
        analyses, source_names = model.analyses, names
        if element.source_definition_id is not None:
            row = store.get_definition(element.source_definition_id)
            if not row or row["kind"] not in {"sheet", "report"}:
                raise DefinitionError(
                    source_text("The source sheet or report is no longer available.")
                )
            source = MODELS[row["kind"]].model_validate_json(row["queryspec_json"])
            analyses = source.analyses
            source_names = output_names(source.spec) if source.spec else list(source.output.fields) if source.output else None
            if source_names is not None and row["kind"] == "sheet":
                source_names = [*source_names, *source.formulas]
        analysis = next((a for a in analyses if a.id == element.analysis_id), None)
        if element.analysis_id and analysis is None:
            raise DefinitionError(
                source_text(
                    "The saved analysis used by this block is no longer available."
                )
            )
        if analysis is None and analyses:
            analysis = analyses[0]
        if element.kind == "chart" and analysis is None:
            raise DefinitionError(
                source_text("Choose a saved analysis for this chart.")
            )
        if element.kind == "summary" and source_names is not None:
            fields = source_names + (
                [f.name for f in analysis.formulas] if analysis else []
            )
            _require_fields([element.field], fields, "summary")
    for rule in model.submit_rules:
        _require_fields(rule.fields, names, "A submit rule")
        if rule.kind == "expression" and not (rule.expression or "").strip():
            raise DefinitionError(
                tr("definitions.an_expression_submit_rule_needs_an_expression_70dad9")
            )
    for form_rule in model.form_rules:
        _require_fields([form_rule.when_field, form_rule.target], names, "A form rule")


def _check_report(model: ReportSpec, store: MetadataStore) -> None:
    if model.source=="notebook":
        if model.spec or model.custom_sql or model.params or not model.output:
            raise DefinitionError(tr("workspace.output_missing"))
        _check_analyses(model.analyses,list(model.output.fields))
        return
    names = [p.name for p in model.params]
    if len(set(names)) != len(names):
        raise DefinitionError(
            tr("definitions.report_parameter_names_must_be_unique_a01a09")
        )
    if model.source == "custom":
        if not (model.custom_sql or "").strip():
            raise DefinitionError(
                tr("definitions.a_custom_report_needs_its_sql_query_128432")
            )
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
        raise DefinitionError(
            tr("definitions.a_query_builder_report_needs_its_query_a15dbd")
        )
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
                tr(
                    "definitions.where_its_parameter_must_filter_the_foreign_52132c",
                    where=where,
                    detail_fk_column=detail.fk_column,
                )
            )


def check_definition(kind: str, model: Any, store: MetadataStore) -> None:
    """Raise :class:`DefinitionError` unless ``model`` can be opened and used."""
    if store.get_connection(model.connection_id) is None:
        raise DefinitionError(
            tr("definitions.choose_an_existing_local_connection_f1dcda")
        )
    if kind == "sheet":
        _check_sheet(model)
    elif kind == "form":
        _check_form(model, store)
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
