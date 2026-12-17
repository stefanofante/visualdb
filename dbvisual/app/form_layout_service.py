"""Pure visual-layout editing and bounded, traceable result-form computation."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import uuid4

from dbvisual.app.form_service import FieldConfig, FormElement, FormSpec, layout_rows
from dbvisual.i18n import t as tr


def effective_layout(model: FormSpec) -> list[FormElement]:
    if model.layout is not None:
        return [element.model_copy(deep=True) for element in model.layout]
    result = []
    for row, fields in enumerate(layout_rows(model.fields)):
        column = 0
        for field in fields:
            result.append(
                FormElement(
                    id="field:" + field.field,
                    kind="field",
                    field=field.field,
                    label=field.label,
                    row=row,
                    column=column,
                    width=field.width,
                )
            )
            column += field.width
    return result


def add_element(model: FormSpec, kind: str, **properties) -> FormElement:
    if model.layout is None:
        model.layout = effective_layout(model)
    element = FormElement(
        id="element_" + uuid4().hex[:12],
        kind=kind,
        row=max((e.row for e in model.layout), default=-1) + 1,
        **properties,
    )
    model.layout.append(element)
    return element


def move_element(
    model: FormSpec, element_id: str, *, row: int, column: int, width: int | None = None
):
    if model.layout is None:
        model.layout = effective_layout(model)
    selected = next(e for e in model.layout if e.id == element_id)
    width = max(1, min(12, width or selected.width))
    column, row = max(0, min(12 - width, column)), max(0, row)
    selected.row, selected.column, selected.width = row, column, width
    placed = [selected]
    for other in sorted(
        (e for e in model.layout if e is not selected), key=lambda e: (e.row, e.column)
    ):
        while any(
            other.row == p.row
            and other.column < p.column + p.width
            and p.column < other.column + other.width
            for p in placed
        ):
            other.row += 1
        placed.append(other)
    model.layout.sort(key=lambda e: (e.row, e.column))


def synchronize_fields(model: FormSpec) -> FormSpec:
    """Keep legacy field settings intact while recording the new visual positions."""
    draft = model.model_copy(deep=True)
    configured = {field.field: field for field in draft.fields}
    for element in effective_layout(draft):
        if element.kind != "field":
            continue
        field = configured.get(element.field)
        if field is None:
            field = FieldConfig(field=element.field)
            draft.fields.append(field)
            configured[element.field] = field
        field.label, field.layout_row, field.width = (
            element.label or field.label,
            element.row + 1,
            element.width,
        )
    return FormSpec.model_validate(draft.model_dump())


def filter_rows(rows, filters: list[FormElement], values: dict[str, Any]):
    from decimal import Decimal

    active = []
    for control in filters:
        value = values.get(control.id, control.default)
        if value is None or value == "":
            continue
        if control.filter_type == "date":
            value = date.fromisoformat(str(value))
        elif control.filter_type == "number":
            value = Decimal(str(value))
        active.append((control, value))
    result = []
    for row in rows:
        include = True
        for control, wanted in active:
            actual = row.get(control.field)
            if actual is None:
                include = False
                break
            if control.filter_type == "date":
                actual = actual.date() if hasattr(actual, "date") else actual
                actual = (
                    date.fromisoformat(str(actual))
                    if isinstance(actual, str)
                    else actual
                )
            elif control.filter_type == "number":
                actual = Decimal(str(actual))
            elif control.filter_type in {"string", "choice"}:
                actual, wanted = str(actual), str(wanted)
            include = {
                "eq": lambda: actual == wanted,
                "ge": lambda: actual >= wanted,
                "le": lambda: actual <= wanted,
                "contains": lambda: str(wanted).casefold() in str(actual).casefold(),
            }[control.filter_operator]()
            if not include:
                break
        if include:
            result.append(dict(row))
    return result


@dataclass
class BlockResult:
    element: FormElement
    source_name: str
    rows: list[dict]
    fields: list[str]
    loaded: int
    truncated: bool
    value: Any = None
    revision: Any = None
    analysis: Any = None
    plot: Any = None
    excluded: int = 0
    all_rows: list[dict] | None = None
    reading: Any = None
    read_at: str = ""
    filters: dict | None = None
    expressions: dict | None = None
    indexes: list | None = None
    calculation: object = None
    metric_name: str = ""


def source_definition(model, element, state):
    """Resolve existing report/sheet definitions without inventing translated IDs."""
    from dbvisual.app.report_service import ReportSpec
    from dbvisual.app.sheet_service import SheetSpec

    if element.source_definition_id is None:
        return tr("designer.main_query"), ReportSpec(
            connection_id=model.connection_id, spec=model.spec, analyses=model.analyses
        )
    definition = state.store.get_definition(element.source_definition_id)
    if not definition or definition["kind"] not in {"sheet", "report"}:
        raise ValueError(
            tr("form_layout_service.the_source_sheet_or_report_is_no_9b718e")
        )
    if definition["kind"] == "report":
        return definition["name"], ReportSpec.from_json(definition["queryspec_json"])
    sheet = SheetSpec.from_json(definition["queryspec_json"])
    result = ReportSpec(
        connection_id=sheet.connection_id, spec=sheet.spec, analyses=sheet.analyses
    )
    # Keep row formulas separate from analysis formulas, just as a sheet does.
    from dbvisual.app.publications import scalar_inputs
    result.__dict__["row_formulas"] = sheet.formulas
    result.__dict__["bindings"] = scalar_inputs(sheet.bindings,sheet.connection_id)
    result.__dict__["rls"] = sheet.rls
    return definition["name"], result


def load_result_blocks(
    model: FormSpec, values: dict[str, Any], state, cancel=None, selections=None
) -> list[BlockResult]:
    """Read each source once, then compute every block from its filtered snapshot."""
    from dbvisual.app.analysis.charts import build_plot
    from dbvisual.app.analysis.dataset import build_revision
    from dbvisual.app.editor_query import collect_params
    from dbvisual.app.numeric import aggregate, to_number
    from dbvisual.app.report_service import load_report
    from dbvisual.app.sheet_service import resolve_saved_engine
    from dbvisual.core.introspect import resolve_table

    elements = effective_layout(model)
    controls = [e for e in elements if e.kind == "filter"]
    cache, sources, results = {}, {}, []
    for element in elements:
        if cancel:
            cancel.check()
        if element.kind not in {"summary", "table", "chart"}:
            continue
        if element.source_definition_id not in sources:
            sources[element.source_definition_id] = source_definition(
                model, element, state
            )
        source_name, source = sources[element.source_definition_id]
        relevant = [f for f in controls if not f.targets or element.id in f.targets]
        prompts = source.params or (source.spec.params if source.spec else [])
        params = {p.name: p.default for p in prompts}
        params.update(
            {f.parameter: values.get(f.id, f.default) for f in relevant if f.parameter}
        )
        params = collect_params(prompts, params)
        key = (element.source_definition_id, repr(sorted(params.items())))
        if key not in cache:
            connection = state.store.get_connection(source.connection_id)
            if not connection:
                raise ValueError(
                    tr(
                        "form_layout_service.the_source_connection_is_not_available_bf0ef9"
                    )
                )
            from dbvisual.app.rls import open_identity

            _, settings = open_identity(
                connection, model.rls or getattr(source, "rls", False)
            )
            engine, metadata = resolve_saved_engine(
                connection, state.secrets, session_settings=settings
            )
            loaded = load_report(
                engine, metadata, source, params, limit=model.source_limit, cancel=cancel
            )
            keys = []
            if source.spec:
                table = resolve_table(metadata, source.spec.main_table)
                aliases = {
                    c.name: c.alias or c.name
                    for c in source.spec.columns
                    if c.table == source.spec.main_table
                }
                keys = [aliases[c.name] for c in table.primary_key if c.name in aliases]
            # A filter may address a calculated column. Materialize sheet formulas
            # once per parameter set before any block selects its own records.
            row_formulas = source.__dict__.get("row_formulas", {})
            prepared = loaded.rows
            if row_formulas:
                from dbvisual.app.formula import FormulaError, evaluate

                bindings = source.__dict__.get("bindings", {})
                prepared = []
                for index, original in enumerate(loaded.rows):
                    if cancel and index % 256 == 0:
                        cancel.check()
                    record = dict(original)
                    for name, expression in row_formulas.items():
                        try:
                            record[name] = evaluate(expression, {**bindings, **record})
                        except FormulaError:
                            record[name] = None
                    prepared.append(record)
            cache[key] = (
                loaded,
                prepared,
                keys,
                datetime.now().astimezone().isoformat(timespec="milliseconds"),
            )
        loaded, prepared, keys, read_at = cache[key]
        rows = filter_rows(
            prepared, [f for f in relevant if not f.parameter], values
        )
        links = {k:v[element.id] for k,v in (selections or {}).items() if element.id in v}
        if links:
            from dbvisual.app.dashboard import select
            rows = select(rows, links)
        analysis = next(
            (a for a in source.analyses if a.id == element.analysis_id), None
        )
        if element.analysis_id and analysis is None:
            raise ValueError(
                tr("form_layout_service.the_saved_analysis_used_by_this_block_ce2a99")
            )
        if analysis is None and source.analyses:
            analysis = source.analyses[0]
        row_formulas = source.__dict__.get("row_formulas", {})
        source_fields = list(loaded.fields) + [
            f for f in row_formulas if f not in loaded.fields
        ]
        revision = build_revision(
            rows,
            source_fields,
            key_fields=keys,
            formulas=analysis.formulas if analysis else [],
            truncated=loaded.truncated,
        )
        result = BlockResult(
            element,
            source_name,
            list(revision.rows),
            list(revision.fields),
            len(loaded.rows),
            loaded.truncated,
            revision=revision,
            analysis=analysis,
        )
        result.all_rows = prepared
        result.read_at = read_at
        result.filters = {
            "params": params,
            "selections": links,
            "controls": [
                (c.field, c.filter_operator, values.get(c.id, c.default))
                for c in relevant
            ],
        }
        result.expressions = dict(row_formulas)
        if analysis:
            result.expressions.update({f.name: f.expression for f in analysis.formulas})
        if element.kind in {"summary","chart"} and element.measure_id:
            import sqlalchemy as sa

            from dbvisual.app.components.measures import source_id
            from dbvisual.app.measures import all_measures, evaluate
            from dbvisual.meta.models import application_objects
            with state.store.engine.connect() as conn:
                owner = conn.scalar(sa.select(application_objects.c.app_id).where(
                    application_objects.c.id == element.measure_id))
            linked = state.store.get_definition(element.source_definition_id) if element.source_definition_id else {
                "id": None, "app_id": owner, "queryspec_json": model.model_dump_json()
            }
            if not linked or not owner or linked["app_id"] != owner:
                raise ValueError(tr("m.msg"))
            book = all_measures(state.store, owner, source_id(state.store, linked))
            if element.measure_id not in book:
                raise ValueError(tr("m.msg"))
            metric = book[element.measure_id]
            records = result.rows
            if element.kind == "summary" and element.indicator:
                from dbvisual.app.indicators import measure
                result.reading = measure(element, records, evaluator=lambda group: evaluate(book, metric.id, group, keys=keys, partial=loaded.truncated).value,
                                         catalog=book, metric=metric, partial=loaded.truncated)
                records = result.reading.current
            calculation = evaluate(book, metric.id, records, keys=keys, partial=loaded.truncated)
            result.calculation = calculation
            result.metric_name = metric.name
            result.value = calculation.value
            result.excluded = len(records) - len(calculation.included)
            result.expressions[metric.name] = metric.expression
        elif element.kind == "summary":
            if element.field not in revision.fields:
                raise ValueError(
                    tr(
                        "form_layout_service.the_source_has_no_field_named_element_146c36",
                        element_field=element.field,
                    )
                )
            candidates = [row.get(element.field) for row in revision.rows]
            numbers = [n for n in map(to_number, candidates) if n is not None]
            result.excluded = len(candidates) - (
                sum(v is not None for v in candidates)
                if element.aggregation == "count"
                else len(numbers)
            )
            result.value = (
                sum(v is not None for v in candidates)
                if element.aggregation == "count"
                else aggregate(numbers, element.aggregation)
            )
            if element.indicator:
                from dbvisual.app.indicators import measure

                result.reading = measure(element, result.rows, partial=loaded.truncated)
                result.value = result.reading.value
                current = result.reading.current
                result.excluded = sum(
                    (
                        row.get(element.field) is None
                        if element.aggregation == "count"
                        else to_number(row.get(element.field)) is None
                    )
                    for row in current
                )
            elif not numbers and element.aggregation != "count":
                result.value = None
        if element.kind == "chart":
            if analysis is None:
                raise ValueError(
                    tr(
                        "form_layout_service.choose_a_saved_analysis_for_this_chart_7dfa87"
                    )
                )
            chart_data = revision
            if element.measure_id:
                from dbvisual.app.dashboard import measured_series
                chart_data, analysis, result.indexes = measured_series(book, metric, analysis, revision)
                result.analysis = analysis
                result.chart_data = chart_data
            result.plot = build_plot(
                chart_data, analysis, source=source_name, parameters=params
            )
        results.append(result)
    return results
