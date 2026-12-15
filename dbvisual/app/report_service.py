"""Report orchestration: read-only data retrieval, params, filters, aggregation.

UI-agnostic and testable. A *Report* is a ``kind='report'`` definition holding a
:class:`ReportSpec`. Unlike sheets/forms it is **read-only** and may run either a
query-spec (via the core compiler) or a custom **read-only** SQL string executed
with bound parameters. Nothing here writes to the target database.
"""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dc_field
from decimal import Context, Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import Engine, MetaData

from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.form_service import resolve_available_values
from dbvisual.app.numeric import Agg, Number, aggregate, exact_sum, to_number
from dbvisual.app.sheet_service import (
    resolve_engine,
)
from dbvisual.core.compiler import compile_select
from dbvisual.core.queryspec import Param, QuerySpec
from dbvisual.core.readonly import (
    bound_query,
    ensure_readonly,
    readonly_connection,
    readonly_result,
)
from dbvisual.core.rowstream import CancelToken, Rows, fetch_limited

__all__ = [
    "Agg",
    "RatioOfSums",
    "TotalOperation",
    "FilterCondition",
    "FilterGroup",
    "GroupNode",
    "ReportParam",
    "ReportSpec",
    "aggregate_summary",
    "column_totals",
    "ensure_readonly",
    "evaluate_filter",
    "filter_rows",
    "flatten_group_rows",
    "group_rows_with_total",
    "group_row_keys",
    "full_text_filter",
    "group_with_subtotals",
    "load_report",
    "load_report_rows",
    "resolve_engine",
    "resolve_param_options",
    "run_custom_sql",
]

GroupSort = Literal["caption", "total"]


class ReportParam(Param):
    """Existing report definitions may use additional provider-specific type names."""

    type: str = "string"


class FilterCondition(BaseModel):
    """A single end-user filter condition on a result column."""

    kind: Literal["condition"] = "condition"
    field: str
    op: Literal["eq", "ne", "lt", "le", "gt", "ge", "contains", "in"]
    value: Any = None


class FilterGroup(BaseModel):
    """A nested AND/OR group of conditions/sub-groups (hierarchical)."""

    kind: Literal["group"] = "group"
    op: Literal["and", "or"] = "and"
    children: list[FilterCondition | FilterGroup] = Field(default_factory=list)


FilterGroup.model_rebuild()


from dbvisual.app.publications import OutputRef
from dbvisual.i18n import t as tr

class ReportSpec(BaseModel):
    """Persisted shape of a report definition."""

    connection_id: int
    source: Literal["builder","custom","notebook"] = "builder"
    output:OutputRef|None=None
    spec: QuerySpec | None = None
    custom_sql: str | None = None
    params: list[ReportParam] = Field(default_factory=list)
    # Result fields that together identify a row of a custom SQL report (for
    # example the key of a view). Declared by the author and checked against
    # every result: used for selections and pinned labels only while each row
    # has a complete, distinct key. A builder report uses its primary key.
    key_fields: list[str] = Field(default_factory=list)
    # Named analyses (charts, statistics, calculated columns) of this report.
    analyses: list[AnalysisSpec] = Field(default_factory=list)

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, raw: str) -> ReportSpec:
        return cls.model_validate_json(raw)


# -- read-only custom SQL ---------------------------------------------------


def run_custom_sql(
    engine: Engine, sql: str, params: dict[str, Any] | None = None
) -> tuple[list[str], list[dict[str, Any]]]:
    """Execute a read-only custom SQL string with bound parameters."""
    with readonly_result(engine, sql, params) as result:
        fields = list(result.keys())
        rows = [dict(r) for r in result.mappings()]
    return fields, rows


# Rows a report loads unless the user picks another limit. Everything a
# report shows (grid, totals, charts, exports) is computed from the loaded rows,
# so the viewer says when the query had more.
DEFAULT_REPORT_ROWS = 50_000
REPORT_ROW_CHOICES = [1_000, 10_000, 50_000, 200_000]


def load_report(
    engine: Engine,
    metadata: MetaData,
    report: ReportSpec,
    param_values: dict[str, Any] | None = None,
    *,
    limit: int | None = DEFAULT_REPORT_ROWS,
    cancel: CancelToken | None = None,
) -> Rows:
    """Load at most ``limit`` report rows, in batches, cancellable.

    ``Rows.truncated`` tells that the query returned more than ``limit`` rows.
    Raises :class:`~dbvisual.core.rowstream.Cancelled` when ``cancel`` fires.
    """
    params = param_values or {}
    if report.source=="notebook":
        from dbvisual.app.publications import resolve
        if not report.output:raise ValueError(tr("workspace.output_missing"))
        return resolve(report.output,report.connection_id,limit,cancel)
    if report.source == "custom":
        if not report.custom_sql:
            return Rows([], [])
        with readonly_connection(engine, report.custom_sql) as conn:
            return fetch_limited(
                conn, bound_query(report.custom_sql, [p.name for p in report.params]),
                params, limit=limit, cancel=cancel
            )
    if report.spec is None:
        return Rows([], [])
    stmt = compile_select(report.spec, metadata, params)
    with engine.connect() as conn:
        return fetch_limited(conn, stmt, limit=limit, cancel=cancel)


def load_report_rows(
    engine: Engine,
    metadata: MetaData,
    report: ReportSpec,
    param_values: dict[str, Any] | None = None,
) -> tuple[list[str], list[dict[str, Any]]]:
    """Load every report row (no limit); see :func:`load_report` for the viewer."""
    loaded = load_report(engine, metadata, report, param_values, limit=None)
    return loaded.fields, loaded.rows


# -- parameter options (incl. cascade) --------------------------------------


def resolve_param_options(
    engine: Engine,
    metadata: MetaData,
    param: ReportParam,
    *,
    main_table: str = "",
    parent_values: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Resolve a parameter's ``{value,label}`` options.

    For a cascade parameter (``depends_on`` + a ``query`` source), the parent's
    value is bound into the dependent query; otherwise the resolver shared with
    form dropdowns is used.
    """
    av = param.available
    if param.depends_on and av.source == "query" and av.query:
        parent = (parent_values or {}).get(param.depends_on)
        with readonly_result(engine, av.query, {param.depends_on: parent}) as result:
            return [
                {"value": r[0], "label": str(r[1] if len(r) > 1 else r[0])}
                for r in result
            ]
    return resolve_available_values(
        engine, metadata, av, main_table=main_table, column=param.name
    )


# -- end-user filters (nested AND/OR) ---------------------------------------


def _match_condition(cond: FilterCondition, row: dict[str, Any]) -> bool:
    actual = row.get(cond.field)
    op = cond.op
    if op == "in":
        values = (
            cond.value if isinstance(cond.value, (list, tuple, set)) else [cond.value]
        )
        return actual in values
    if op == "contains":
        return actual is not None and str(cond.value).lower() in str(actual).lower()
    if op == "eq":
        return actual == cond.value
    if op == "ne":
        return actual != cond.value
    if actual is None or cond.value is None:
        return False
    if op == "lt":
        return actual < cond.value
    if op == "le":
        return actual <= cond.value
    if op == "gt":
        return actual > cond.value
    if op == "ge":
        return actual >= cond.value
    return False


def evaluate_filter(node: FilterCondition | FilterGroup, row: dict[str, Any]) -> bool:
    """Evaluate a (possibly nested) filter node against a row."""
    if isinstance(node, FilterGroup):
        if not node.children:
            return True
        results = (evaluate_filter(child, row) for child in node.children)
        return all(results) if node.op == "and" else any(results)
    return _match_condition(node, row)


def filter_rows(
    rows: list[dict[str, Any]], node: FilterCondition | FilterGroup | None
) -> list[dict[str, Any]]:
    """Return only the rows satisfying the filter tree (grid-side filtering)."""
    if node is None:
        return rows
    return [r for r in rows if evaluate_filter(node, r)]


def full_text_filter(
    rows: list[dict[str, Any]], text_query: str, fields: list[str]
) -> list[dict[str, Any]]:
    """Filter rows whose any listed field contains ``text_query`` (case-insensitive)."""
    q = (text_query or "").strip().lower()
    if not q:
        return rows
    out = []
    for r in rows:
        hay = " ".join(
            "" if r.get(f) is None else str(r.get(f)) for f in fields
        ).lower()
        if q in hay:
            out.append(r)
    return out


# -- aggregation ------------------------------------------------------------


def aggregate_summary(
    rows: list[dict[str, Any]],
    *,
    category: str,
    value: str,
    series: str | None = None,
    agg: Agg = "sum",
) -> dict[str, Any]:
    """Aggregate ``value`` by ``category`` (and optional ``series``).

    Returns ``{"categories": [...], "series": [{"name", "data": [...]}], "matrix"}``
    suitable for an ECharts bar/line option. This is the *summary/pivot* result:
    the aggregated numbers, independent of the chart rendering. Values stay exact
    (``int``/``Decimal``); a category/series pair without rows aggregates to 0.
    """
    categories = sorted(
        {r.get(category) for r in rows if r.get(category) is not None},
        key=lambda x: str(x),
    )
    series_names = (
        sorted(
            {r.get(series) for r in rows if r.get(series) is not None},
            key=lambda x: str(x),
        )
        if series
        else [None]
    )
    # One pass over the rows: bucket the numeric values per (series, category).
    buckets: dict[Any, dict[Any, list[Number]]] = {
        sname: {c: [] for c in categories} for sname in series_names
    }
    for r in rows:
        sname = r.get(series) if series is not None else None
        cat = r.get(category)
        if sname not in buckets or cat not in buckets[sname]:
            continue
        num = to_number(r.get(value))
        if num is not None:
            buckets[sname][cat].append(num)
        elif agg == "count" and r.get(value) is not None:
            buckets[sname][cat].append(0)  # counted, value irrelevant
    matrix: dict[Any, dict[Any, Number]] = {
        sname: {c: aggregate(v, agg) for c, v in per_cat.items()}
        for sname, per_cat in buckets.items()
    }

    series_out = [
        {
            "name": "" if sname is None else str(sname),
            "data": [matrix[sname][c] for c in categories],
        }
        for sname in series_names
    ]
    return {
        "categories": [str(c) for c in categories],
        "series": series_out,
        "matrix": matrix,
    }


@dataclass(frozen=True)
class RatioOfSums:
    """Percentage of the summed columns, evaluated on the current detail rows."""

    numerator: str
    denominator: str

    def compute(self, rows: list[dict[str, Any]]) -> Decimal | None:
        def total(field):
            values = [n for row in rows if (n := to_number(row.get(field))) is not None]
            return Decimal(exact_sum(values)) if values else None

        top, bottom = total(self.numerator), total(self.denominator)
        if top is None or not bottom:
            return None
        precision = max(len(n.as_tuple().digits) for n in (top, bottom)) + 12
        ctx = Context(prec=max(28, precision))
        return ctx.divide(ctx.multiply(top, Decimal(100)), bottom)


TotalOperation = Agg | RatioOfSums


def column_totals(
    rows: list[dict[str, Any]], aggs: dict[str, TotalOperation]
) -> dict[str, Number | None]:
    """Compute per-column aggregates over ``rows`` (used for report totals).

    ``count`` counts non-NULL cells of any type; the other aggregates use the
    numeric cells only and stay exact for integers and decimals.
    """
    totals: dict[str, Number | None] = {}
    for field_name, agg in aggs.items():
        if isinstance(agg, RatioOfSums):
            totals[field_name] = agg.compute(rows)
            continue
        if agg == "count":
            totals[field_name] = sum(1 for r in rows if r.get(field_name) is not None)
            continue
        nums = [
            n for n in (to_number(r.get(field_name)) for r in rows) if n is not None
        ]
        totals[field_name] = aggregate(nums, agg)
    return totals


# -- grouping with subtotals ------------------------------------------------


@dataclass
class GroupNode:
    """A single grouping node with its subtotals and either sub-groups or rows.

    ``rows`` is populated only at the deepest level; intermediate levels carry
    ``groups`` instead. ``subtotals`` holds the aggregated value per configured
    field for all detail rows under this node.
    """

    field: str
    key: Any
    caption: str
    level: int
    count: int
    subtotals: dict[str, Number | None]
    path: str = ""
    closed: bool = False
    groups: list[GroupNode] = dc_field(default_factory=list)
    rows: list[dict[str, Any]] = dc_field(default_factory=list)


def _sort_nodes(
    nodes: list[GroupNode], sort_by: GroupSort, total_field: str | None, desc: bool
) -> None:
    if sort_by == "total":
        tf = total_field
        nodes.sort(key=lambda n: n.subtotals.get(tf) or 0, reverse=desc)
        # Undefined ratios sort last in both directions.
        nodes.sort(key=lambda n: n.subtotals.get(tf) is None)
    else:
        nodes.sort(key=lambda n: n.caption.lower(), reverse=desc)


def group_with_subtotals(
    rows: list[dict[str, Any]],
    group_by: list[str],
    value_aggs: dict[str, TotalOperation],
    *,
    sort_by: GroupSort = "caption",
    descending: bool = False,
    total_field: str | None = None,
) -> list[GroupNode]:
    """Group ``rows`` by ``group_by`` (multi-level) with per-group subtotals.

    ``value_aggs`` maps a field to its aggregate (sum/avg/count/min/max), applied
    or a RatioOfSums at every group level. Groups are ordered by ``caption`` or by the subtotal of
    ``total_field`` (defaults to the first ``value_aggs`` field). Works on already
    filtered rows, so it stays consistent with ``full_text_filter``/``filter_rows``.
    """
    if not group_by:
        return []
    tf = total_field or (next(iter(value_aggs)) if value_aggs else None)

    def build(
        subset: list[dict[str, Any]], levels: list[str], level: int
    ) -> list[GroupNode]:
        from dbvisual.app.grouping import Level,captions,marker
        current = Level.load(levels[0])
        buckets: dict[Any, list[dict[str,Any]]] = {}
        names=captions(subset,current)
        for row in subset:
            buckets.setdefault(marker(current.extract(row)),[]).append(row)
        nodes=[]
        for ident,grp in buckets.items():
            node=GroupNode(
                field=" + ".join(current.keys),
                key=current.extract(grp[0]),
                caption=names[ident],
                level=level,
                count=len(grp),
                subtotals=column_totals(grp, value_aggs),
            )
            if len(levels) > 1:
                node.groups = build(grp, levels[1:], level + 1)
            else:
                node.rows = grp
            nodes.append(node)
        _sort_nodes(nodes, sort_by, tf, descending)
        return nodes

    return build(rows, group_by, 0)


def group_row_keys(detail_fields):
    """Choose rendering keys that do not collide with any result column."""
    used = set(detail_fields)
    keys = {}
    for name in ("_type", "_level", "_group", "_count"):
        candidate = name
        while candidate in used:
            candidate += "_"
        used.add(candidate)
        keys[name] = candidate
    return keys


def flatten_group_rows(
    nodes: list[GroupNode], detail_fields: list[str]
) -> list[dict[str, Any]]:
    """Flatten a group tree into aggrid-ready rows tagged for rendering.

    Emits, per node: a ``group`` header row (caption + count), the detail rows
    (deepest level only), then a ``subtotal`` row carrying the aggregates. Each
    row has rendering keys for type and indentation. :func:`group_row_keys`
    chooses their names without colliding with the query's output fields.
    """
    keys = group_row_keys(detail_fields)
    out: list[dict[str, Any]] = []
    for node in nodes:
        header: dict[str, Any] = {
            keys["_type"]: "group",
            keys["_level"]: node.level,
            keys["_group"]: f"{node.field}: {node.caption}",
            keys["_count"]: node.count,
        }
        out.append(header)
        if node.groups:
            out.extend(flatten_group_rows(node.groups, detail_fields))
        else:
            for r in node.rows:
                detail: dict[str, Any] = {keys["_type"]: "detail", keys["_level"]: node.level + 1}
                for f in detail_fields:
                    detail[f] = r.get(f)
                out.append(detail)
        subtotal: dict[str, Any] = {
            keys["_type"]: "subtotal",
            keys["_level"]: node.level,
            keys["_group"]: f"Subtotal {node.caption}",
        }
        subtotal.update(node.subtotals)
        out.append(subtotal)
    return out


def group_rows_with_total(tree, fields, rows, value_aggs):
    """Use the same original detail rows for the grand total in every format."""
    from dbvisual.i18n import t

    flat = flatten_group_rows(tree, fields)
    if value_aggs:
        keys = group_row_keys(fields)
        flat.append({
            keys["_type"]: "subtotal",
            keys["_level"]: 0,
            keys["_count"]: len(rows),
            keys["_group"]: str(t("workspace.group_total")),
            **column_totals(rows, value_aggs),
        })
    return flat
