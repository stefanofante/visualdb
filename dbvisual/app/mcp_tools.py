"""Typed MCP operations over explicit DBVisual grants. No raw SQL or code tool."""

from __future__ import annotations

from contextlib import contextmanager
import json
import re
import threading
import time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
import sqlalchemy as sa

from dbvisual.app.ai.conversation import (
    SENSITIVE,
    describe_schema,
    dumps,
    fingerprint,
    schema_signature,
)
from dbvisual.app.ai.proposals import Proposal, Condition, compile_draft
from dbvisual.app.formula import evaluate, validate_expression, names_used
from dbvisual.app.mcp_access import Denied, require
from dbvisual.app.rls import open_identity
from dbvisual.app.sheet_service import resolve_saved_engine


class Empty(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Database(Empty):
    database_id: str = Field(
        min_length=1,
        max_length=128,
        description="Opaque database identifier from list_databases",
    )


class Table(Database):
    table: str = Field(min_length=1, max_length=256)


class Query(Table):
    columns: list[str] = Field(min_length=1, max_length=32)
    filters: list[Condition] = Field(default_factory=list, max_length=12)
    limit: int = Field(default=20, ge=1, le=500)
    order_by: str = ""
    descending: bool = False


class Aggregate(Table):
    column: str
    operation: Literal["sum", "avg", "min", "max", "count"]
    group_by: list[str] = Field(default_factory=list, max_length=6)
    filters: list[Condition] = Field(default_factory=list, max_length=12)


class Statistics(Table):
    column: str
    filters: list[Condition] = Field(default_factory=list, max_length=12)


class ObjectRef(Database):
    object_id: str = Field(min_length=1, max_length=128)


class FormulaRef(ObjectRef):
    name: str


class Expression(Table):
    expression: str = Field(min_length=1, max_length=2048)


class Propose(Database):
    proposal: Proposal


TOOLS = {}


def register(right, model, **entries):
    for name, description in entries.items():
        TOOLS[name] = (right, model, description)


register(
    "schema",
    Empty,
    list_databases="List the permitted database identifiers and engines.",
)
register(
    "schema",
    Database,
    describe_database="Describe explicitly shared tables, column types and relationships.",
    list_tables="List selected base tables.",
    list_views="List selected views.",
    list_relationships="List complete foreign keys between permitted columns.",
)
register(
    "schema",
    Table,
    describe_table="Describe selected column types and foreign keys.",
    list_columns="List permitted fields and types.",
)
register(
    "rows",
    Query,
    preview_data="Preview bounded projected rows matching typed filters.",
    query_readonly="Read a projection using typed filters, sorting and a limit. SQL text is not accepted.",
)
register(
    "aggregate",
    Aggregate,
    aggregate_data="Group by typed columns and compute one numeric aggregate.",
)
register(
    "schema",
    Query,
    describe_selection="Describe a projection without disclosing any values.",
)
register(
    "aggregate",
    Statistics,
    get_data_statistics="Count non-null observations and calculate mean, minimum and maximum.",
)
KINDS = {
    "list_" + kind + "s": kind
    for kind in (
        "sheet",
        "workbook",
        "form",
        "report",
        "chart",
        "dashboard",
        "notebook",
    )
}
for name, kind in KINDS.items():
    register("schema", Database, **{name: "List approved " + kind + " objects."})
register(
    "schema",
    ObjectRef,
    describe_object="Describe an authorized object and its stable identifier.",
    describe_chart_source="Describe the authorized fields of a chart source.",
)
register(
    "formulas",
    ObjectRef,
    list_formulas="List formula names from the authorized object.",
)
register(
    "formulas",
    FormulaRef,
    describe_formula="Inspect a single approved expression and its input fields.",
)
register(
    "formulas",
    Expression,
    validate_formula="Validate a DBVisual expression against approved columns.",
    preview_formula="Evaluate a formula over at most ten permitted rows. Requires row and transmission rights.",
)
register(
    "results",
    ObjectRef,
    get_analysis_results="Read reviewed, saved notebook results without running cells.",
)
PROPOSALS = {
    "query": "report",
    "sheet": "sheet",
    "form": "form",
    "report": "report",
    "chart": "report",
    "dashboard": "dashboard",
    "formula": "sheet",
    "notebook": "notebook",
}
for action in PROPOSALS:
    register(
        "propose",
        Propose,
        **{
            "propose_" + action: "Queue an editable "
            + action
            + " for local review. No execution or automatic save."
        },
    )


def describe_tools(grant):
    entries = []
    for name, (right, model, description) in TOOLS.items():
        if right not in grant.rights:
            continue
        if right in {"rows", "aggregate", "results"} and "deliver" not in grant.rights:
            continue
        if name == "preview_formula" and not {"deliver", "rows"} <= grant.rights:
            continue
        schema = model.model_json_schema()
        entries.append(
            dict(
                name=name,
                description=description,
                inputSchema=schema,
                annotations=dict(
                    readOnlyHint=right != "propose",
                    destructiveHint=False,
                    openWorldHint=False,
                ),
            )
        )
    return entries


PRIVATE = re.compile(
    r"(?:[a-zA-Z]:[\\/]|^[/~\\]|://|(?:bearer|password|token|key)\s*[=: ]|^sk-[a-zA-Z0-9_-]{10})",
    re.I,
)


def safe_value(value):
    require(not isinstance(value, (bytes, bytearray, memoryview, dict, list, tuple)))
    if isinstance(value, str):
        require(len(value) <= 4096 and not PRIVATE.search(value))
    return value


def catalog(state, cid, base=None):
    """Object IDs are bound to their definition and revision in the grant."""
    from dbvisual.app.notebook_store import list_notebooks, load_notebook

    items = {}
    for row in state.store.list_definitions():
        try:
            spec = json.loads(row["queryspec_json"])
        except (ValueError, TypeError):
            continue
        if spec.get("connection_id") != cid:
            continue
        key = "d-" + str(row["id"])
        kind = row["kind"]
        if kind == "form" and spec.get("mode") == "results":
            kind = "dashboard"
        items[key] = (kind, row["name"], spec)
        if kind == "sheet" and (spec.get("formulas") or spec.get("analyses")):
            items["w-" + str(row["id"])] = ("workbook", row["name"], spec)
        for analysis in spec.get("analyses", []):
            if analysis.get("chart"):
                items[key + "-" + analysis["id"]] = (
                    "chart",
                    analysis.get("name") or row["name"],
                    dict(spec=spec.get("spec"), analysis=analysis),
                )
    for info in list_notebooks(base):
        try:
            notebook = load_notebook(info.name, base)
            key = "d-" + str((notebook.source or {}).get("definition_id"))
            if key not in items:
                continue
            items["n-" + fingerprint(info.name)[:24]] = (
                "notebook",
                info.name,
                dict(source=key, revision=info.modified.isoformat(), size=info.size),
            )
        except (ValueError, AttributeError, OSError):
            continue
    return items


def available_fields(meta, state, cid):
    hidden = set()
    for row in state.store.list_definitions():
        try:
            spec = json.loads(row["queryspec_json"])
        except (ValueError, TypeError):
            continue
        if spec.get("connection_id") != cid:
            continue
        hidden.update(spec.get("attachment_fields", []))
        for field in (spec.get("spec") or {}).get("columns", []):
            if field.get("alias") in hidden:
                hidden.add(field["name"])
    return {
        key: [
            c.name
            for c in table.c
            if c.name not in hidden
            and not SENSITIVE.search(c.name)
            and not isinstance(
                c.type,
                (sa.LargeBinary, sa.JSON, sa.ARRAY, sa.PickleType, sa.types.NullType),
            )
        ]
        for key, table in meta.tables.items()
        if not SENSITIVE.search(key) and not PRIVATE.search(key)
    }


@contextmanager
def reading(engine):
    """DB-level deadlines in addition to the protocol deadline. No pooled state changes."""
    with engine.connect() as conn:
        driver = conn.connection.driver_connection
        deadline = time.monotonic() + 3
        name = engine.dialect.name
        timer = None
        if name == "sqlite":
            driver.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            conn.exec_driver_sql("PRAGMA query_only=ON")
        elif name == "postgresql":
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")
            conn.exec_driver_sql("SET LOCAL statement_timeout = '3000ms'")
        elif name == "duckdb":
            timer = threading.Timer(3, driver.interrupt)
            timer.start()
        else:
            raise Denied()
        try:
            yield conn
        finally:
            if timer:
                timer.cancel()
                timer.join()
            if name == "sqlite":
                driver.set_progress_handler(None, 0)
                conn.invalidate()
            else:
                conn.rollback()


def read_rows(engine, table, args, limit, mode):
    col = table.c

    def numeric(field):
        require(isinstance(field.type, (sa.Numeric, sa.Integer, sa.Float)))
        return field

    if mode == "aggregate_data":
        fields = [col[n] for n in args.group_by]
        value = col[args.column]
        if args.operation != "count":
            numeric(value)
        expr = getattr(sa.func, args.operation)(value).label("result")
        stmt = sa.select(*fields, expr).group_by(*fields)
    elif mode == "get_data_statistics":
        value = numeric(col[args.column])
        stmt = sa.select(
            *(
                getattr(sa.func, n)(value).label(n)
                for n in ("count", "avg", "min", "max")
            )
        )
    else:
        stmt = sa.select(*(col[n] for n in args.columns))
        if args.order_by:
            field = col[args.order_by]
            stmt = stmt.order_by(field.desc() if args.descending else field.asc())
        limit = min(args.limit, limit)
    for condition in args.filters:
        op = {
            "eq": "__eq__",
            "ne": "__ne__",
            "lt": "__lt__",
            "le": "__le__",
            "gt": "__gt__",
            "ge": "__ge__",
        }[condition.op]
        stmt = stmt.where(getattr(col[condition.field], op)(condition.value))
    with reading(engine) as conn:
        result = []
        size = 0
        for row in conn.execute(stmt.limit(limit + 1)).mappings():
            if len(result) == limit:
                return dict(rows=result, truncated=True)
            data = {k: safe_value(v) for k, v in row.items()}
            size += len(dumps(data).encode())
            require(size <= 128 * 1024)
            result.append(data)
        return dict(rows=result, truncated=False)


class Gateway:
    def __init__(self, state, registry):
        self.state = state
        self.registry = registry

    def execute(self, token, transport, tool, arguments):
        cid, grant = self.registry.check(token, transport)
        ok = False
        try:
            require(tool in TOOLS)
            right, model, _ = TOOLS[tool]
            require(right in grant.rights)
            if right in ("rows", "aggregate", "results"):
                require("deliver" in grant.rights)
            args = model.model_validate(arguments)
            row = grant.verify(self.state)
            value = self.run(grant, cid, row, tool, args)
            require(len(dumps(value).encode()) <= 192 * 1024)
            require(self.registry.check(token, transport) == (cid, grant))
            grant.verify(self.state)
            ok = True
            return value
        finally:
            self.registry.audit(cid, tool if tool in TOOLS else "unknown", ok)

    def run(self, grant, cid, row, tool, args):
        if tool == "list_databases":
            return [{"database_id": grant.resource, "engine": row["dialect"]}]
        require(args.database_id == grant.resource)
        if isinstance(args, ObjectRef) or tool in KINDS:
            return self.object(grant, tool, args)
        _, settings = open_identity(row, row["dialect"] == "postgresql")
        engine, meta = resolve_saved_engine(
            row, self.state.secrets, session_settings=settings, refresh=True
        )
        allowed = available_fields(meta, self.state, grant.cid)
        for key, fields in grant.fields.items():
            require(key in allowed and fields and set(fields) <= set(allowed[key]))
        if tool in ("list_tables", "list_views"):
            views = set()
            inspector = sa.inspect(engine)
            for key in grant.fields:
                table = meta.tables[key]
                if table.name in inspector.get_view_names(schema=table.schema):
                    views.add(key)
            return sorted(views if tool == "list_views" else set(grant.fields) - views)
        schema = describe_schema(meta, grant.fields)
        if tool == "describe_database":
            return schema
        if tool == "list_relationships":
            return {
                k: s["relationships"] for k, s in schema.items() if s["relationships"]
            }
        if isinstance(args, Propose):
            action = tool.removeprefix("propose_")
            plan = args.proposal
            require(plan.kind == PROPOSALS[action] and not plan.save)
            if action == "chart":
                require(plan.chart)
            if action == "formula":
                require(plan.formulas)
            compile_draft(
                plan, grant.cid, grant.fields, meta, engine.dialect, self.state.store
            )
            return {
                "review_id": self.registry.queue(
                    cid, plan, schema_signature(meta, grant.fields)
                ),
                "status": "pending_local_review",
            }
        require(args.table in schema)
        if tool == "describe_table":
            return schema[args.table]
        if tool == "list_columns":
            return schema[args.table]["columns"]
        table = meta.tables[args.table]
        fields = set(grant.fields[args.table])
        if isinstance(args, Expression):
            validate_expression(args.expression)
            used = names_used(args.expression)
            require(used and used <= fields)
            if tool == "validate_formula":
                return dict(valid=True, columns=sorted(used))
            require({"rows", "deliver"} <= grant.rights)
            query = Query(
                database_id=grant.resource,
                table=args.table,
                columns=sorted(used),
                limit=10,
            )
            preview = read_rows(engine, table, query, grant.limit, tool)
            return [
                safe_value(evaluate(args.expression, r, missing=True))
                for r in preview["rows"]
            ]
        used = {cond.field for cond in args.filters}
        if isinstance(args, Query):
            used.update(args.columns)
            if args.order_by:
                used.add(args.order_by)
        else:
            used.add(args.column)
            used.update(getattr(args, "group_by", []))
        require(used <= fields)
        if tool == "describe_selection":
            return {k: schema[args.table]["columns"][k] for k in args.columns}
        return read_rows(engine, table, args, grant.limit, tool)

    def object(self, grant, tool, args):
        items = catalog(self.state, grant.cid, self.registry.base)
        selected = {
            k: item
            for k, item in items.items()
            if grant.objects.get(k) == fingerprint(item)
        }

        def describe(k):
            kind, name, _ = selected[k]
            return dict(object_id=k, kind=kind, name=safe_value(name))

        if tool in KINDS:
            return [
                describe(k) for k, item in selected.items() if item[0] == KINDS[tool]
            ]
        key = args.object_id
        require(key in selected)
        kind, name, spec = selected[key]
        if tool == "describe_object":
            return describe(key)
        if tool == "get_analysis_results":
            from dbvisual.app.notebook_store import load_notebook
            from dbvisual.notebook.document import PUBLISHED_MIME
            from dbvisual.app.publications import reference, resolve

            require(kind == "notebook" and spec["source"] in selected)
            require(self.state.store.get_connection(grant.cid)["dialect"] == "sqlite")
            notebook = load_notebook(name, self.registry.base)
            result = []
            remaining = grant.limit
            for cell in notebook.cells:
                for output in cell.outputs:
                    payload = output.get("data", {}).get(PUBLISHED_MIME)
                    if not payload:
                        continue
                    fields = payload["fields"]
                    require(
                        all(
                            not SENSITIVE.search(n) and not PRIVATE.search(n)
                            for n in fields
                        )
                    )
                    resolved = resolve(
                        reference(notebook, cell, payload),
                        grant.cid,
                        limit=remaining,
                        state=self.state,
                        base=self.registry.base,
                    )
                    rows = resolved.rows
                    result.append(
                        dict(
                            name=safe_value(payload["name"]),
                            total=payload["total"],
                            truncated=resolved.truncated,
                            rows=[
                                {k: safe_value(v) for k, v in row.items()}
                                for row in rows
                            ],
                        )
                    )
                    remaining -= len(rows)
            require(
                catalog(self.state, grant.cid, self.registry.base).get(key)
                == (kind, name, spec)
            )
            return result
        query = spec.get("spec") or {}
        fields = set()
        for c in query.get("columns", []):
            if c["name"] in grant.fields.get(c["table"], []):
                fields.add(c.get("alias") or c["name"])
        if tool == "describe_chart_source":
            require(kind == "chart")
            return dict(object_id=key, columns=sorted(fields))
        formulas = {
            n: x for n, x in spec.get("formulas", {}).items() if not SENSITIVE.search(n)
        }
        for f in spec.get("analysis", {}).get("formulas", []):
            formulas[f["name"]] = f["expression"]
        approved = {}
        for n, expr in formulas.items():
            if (
                not names_used(expr) - fields
                and not PRIVATE.search(expr)
                and not SENSITIVE.search(expr)
            ):
                fields.add(n)
                approved[n] = expr
        if tool == "list_formulas":
            return sorted(approved)
        return dict(
            name=args.name,
            expression=approved[args.name],
            fields=sorted(names_used(approved[args.name])),
        )
