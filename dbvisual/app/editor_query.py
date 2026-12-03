"""Bound parameters and bounded database pages for editable definitions."""

from dbvisual.i18n import t as tr


from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import Engine, MetaData, func, select

from dbvisual.core.compiler import compile_select
from dbvisual.core.introspect import resolve_table
from dbvisual.core.queryspec import Param, QuerySpec


def collect_params(prompts: list[Param], inputs: dict[str, Any]) -> dict[str, Any]:
    """Convert prompt inputs to typed bind values; blank optional prompts are omitted.

    Raises ``ValueError`` with a message for the user when a required prompt is
    blank or a value does not have the prompt's type.
    """
    values = {}

    def boolean(value):
        names = {"true": True, "1": True, "false": False, "0": False}
        return names[str(value).strip().lower()]

    convert = {
        "integer": int,
        "float": float,
        "boolean": boolean,
        "date": date.fromisoformat,
        "datetime": datetime.fromisoformat,
    }
    for prompt in prompts:
        raw = inputs.get(prompt.name, prompt.default)
        if raw is None or raw == "" or raw == []:
            if prompt.required:
                raise ValueError(
                    tr(
                        "editor_query.enter_a_value_for_prompt_label_or_c10ca2",
                        prompt_label_or_prompt_name=prompt.label or prompt.name,
                    )
                )
            continue
        if prompt.multi and not isinstance(raw, list):
            raw = [v.strip() for v in str(raw).split(",") if v.strip()]
        items = raw if prompt.multi else [raw]
        try:
            cast = convert.get(prompt.type, str)
            items = [cast(str(v)) for v in items]
        except (KeyError, ValueError) as exc:
            raise ValueError(
                tr(
                    "editor_query.invalid_prompt_type_for_prompt_label_or_702943",
                    prompt_type=prompt.type,
                    prompt_label_or_prompt_name=prompt.label or prompt.name,
                )
            ) from exc
        if prompt.required and not items:
            raise ValueError(
                tr(
                    "editor_query.enter_a_value_for_prompt_label_or_c10ca2",
                    prompt_label_or_prompt_name=prompt.label or prompt.name,
                )
            )
        values[prompt.name] = items if prompt.multi else items[0]
    return values


@dataclass
class QueryPage:
    """One page of rows, its zero-based index and whether another page follows."""

    rows: list[dict[str, Any]]
    index: int = 0
    has_next: bool = False


def count_rows(engine: Engine, metadata: MetaData, spec: QuerySpec, inputs) -> int:
    """Number of rows the query returns for ``inputs`` (one ``COUNT`` query)."""
    values = collect_params(spec.params, inputs)
    query = compile_select(spec, metadata, values).order_by(None).subquery()
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(query)).scalar_one())


def fetch_page(
    engine: Engine, metadata: MetaData, spec: QuerySpec, inputs, index=0, size=50
) -> QueryPage:
    """Fetch page ``index`` of at most ``size`` (1-500) rows, ordered by the key.

    One extra row is requested to learn whether a next page exists. A table
    without a primary key has no stable order: only its first page is served.
    """
    if not 1 <= size <= 500 or index < 0:
        raise ValueError(tr("editor_query.invalid_database_page_fa8f73"))
    values = collect_params(spec.params, inputs)
    table = resolve_table(metadata, spec.main_table)
    keys = list(table.primary_key)
    stmt = compile_select(spec, metadata, values)
    if not keys:
        # A keyless table can be previewed, but rows have no stable identity for paging.
        if index:
            raise ValueError(tr("editor_query.paging_requires_a_primary_key_7889b2"))
        stmt = stmt.limit(size)
    else:
        stmt = stmt.order_by(*keys).limit(size + 1).offset(index * size)
    with engine.connect() as conn:
        rows = [dict(r) for r in conn.execute(stmt).mappings()]
    return QueryPage(rows[:size], index, len(rows) > size)
