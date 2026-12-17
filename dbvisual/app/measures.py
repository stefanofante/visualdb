"""Application measures. No generated SQL or evaluation of user code."""

from __future__ import annotations

import ast
import decimal
import json
import operator
import re
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from dbvisual.app.numeric import to_number
from dbvisual.meta import objects

OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
AGGREGATES = {"sum", "avg", "min", "max", "count", "rows"}


class Binding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["field", "measure", "cell", "publication"] = "field"
    target: str = Field(min_length=1, max_length=512)
    unit: str = ""
    dtype: Literal["number", "any"] = "number"
    revision: str = ""


class Measure(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-f0-9]{32}$")
    revision: int = Field(default=0, ge=0)
    source: str = Field(min_length=1)
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    expression: str = Field(min_length=1, max_length=1024)
    operands: dict[str, Binding]
    level: Literal["row", "group"] = "row"
    aggregation: Literal["sum", "avg", "min", "max", "count"] = "sum"
    missing: Literal["exclude", "zero", "error"] = "exclude"
    unit: str = ""
    digits: int = Field(default=2, ge=0, le=28)
    precision: int = Field(default=76, ge=16, le=256)
    rounding: Literal["ROUND_HALF_EVEN", "ROUND_HALF_UP", "ROUND_DOWN"] = (
        "ROUND_HALF_EVEN"
    )

    def display(self, value):
        if value is None:
            return "—"
        with decimal.localcontext() as ctx:
            ctx.rounding = self.rounding
            return format(value, f".{self.digits}f")


@lru_cache(maxsize=256)
def parse(expression: str):
    try:
        tree = ast.parse(expression.strip(), mode="eval").body
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("expression") from exc
    if sum(1 for _ in ast.walk(tree)) > 128:
        raise ValueError("limit")

    def visit(node, nested=False):
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            value = Decimal(
                ast.get_source_segment(expression.strip(), node).replace("_", "")
            )
            if not value.is_finite() or abs(value.adjusted()) > 512:
                raise ValueError("limit")
            return ("number", value)
        if isinstance(node, ast.Name):
            return ("name", node.id)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return (type(node.op), visit(node.operand, nested))
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            return (type(node.op), visit(node.left, nested), visit(node.right, nested))
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and not node.keywords
        ):
            op = node.func.id
            if op in AGGREGATES and len(node.args) == (0 if op == "rows" else 1):
                if nested:
                    raise ValueError("aggregate")
                return (op, *(visit(x, True) for x in node.args))
            if (
                op == "round"
                and len(node.args) == 2
                and isinstance(node.args[1], ast.Constant)
            ):
                n = node.args[1].value
                if type(n) is int and 0 <= n <= 28:
                    return (op, visit(node.args[0], nested), n)
        raise ValueError("expression")

    return visit(tree)


def names(tree):
    if tree[0] == "name":
        yield tree[1]
    for child in tree[1:]:
        if isinstance(child, tuple):
            yield from names(child)


def _unit(label):
    return Counter({label: 1}) if label and label != "%" else Counter()


def validate(catalog: dict[str, Measure], fields: dict[str, set[str]] | None = None):
    """Check graph and levels even for unused paths. Units use signed powers."""
    done = {}

    def check(key, path):
        if key in path or len(path) >= 48:
            raise ValueError(" → ".join(catalog[i].name for i in (*path, key)))
        if key in done:
            return done[key]
        m = catalog[key]
        tree = parse(m.expression)
        if not m.name.strip() or set(names(tree)) != set(m.operands):
            raise ValueError(m.name + " · operands")

        def walk(t, inside=False):
            op = t[0]
            if op == "number":
                return Counter()
            if op == "name":
                b = m.operands[t[1]]
                if b.kind == "measure":
                    other = catalog.get(b.target)
                    if not other or other.source != m.source:
                        raise ValueError(m.name + " → " + b.target)
                    if other.level != (
                        "row" if inside or m.level == "row" else "group"
                    ):
                        raise ValueError("aggregate · " + other.name)
                    return check(b.target, (*path, key))
                if fields is not None and b.target not in fields.get(m.source, set()):
                    raise ValueError(b.target)
                if m.level == "group" and not inside:
                    raise ValueError("aggregate · " + t[1])
                return _unit(b.unit)
            if op in AGGREGATES:
                if m.level != "group":
                    raise ValueError("aggregate")
                u = walk(t[1], True) if len(t) > 1 else Counter()
                return Counter() if op in {"rows", "count"} else u
            left = walk(t[1], inside)
            if op not in OPS:
                return left
            right = walk(t[2], inside)
            if op in (ast.Add, ast.Sub):
                if left != right and left and right:
                    raise ValueError("unit · " + m.name)
                return left or right
            total = left.copy()
            if op == ast.Mult:
                total.update(right)
            else:
                total.subtract(right)
            return Counter({k: v for k, v in total.items() if v})

        u = walk(tree)
        if m.unit and u and u != _unit(m.unit):
            raise ValueError("unit · " + m.name)
        done[key] = _unit(m.unit) if m.unit else u
        return done[key]

    seen = set()
    for key, m in catalog.items():
        caption = (m.source, m.name.strip().casefold())
        if key != m.id or caption in seen:
            raise ValueError(m.name)
        seen.add(caption)
        check(key, ())


@dataclass(frozen=True)
class Result:
    measure_id: str
    revision: int
    source_revision: str
    value: Decimal | int | None
    reason: str
    details: tuple
    scope: str
    partial: bool
    preview: bool
    dependencies: tuple

    @property
    def included(self):
        return tuple(k for k, _, s in self.details if not s)

    def export(self):
        from dataclasses import asdict

        return json.dumps(
            {
                **asdict(self),
                "included": self.included,
                "excluded": tuple((k, s) for k, _, s in self.details if s),
            },
            default=str,
            ensure_ascii=False,
            allow_nan=False,
        ).encode()


def input_fields(catalog, measure):
    """Trace saved identities to the source fields shown in a measure preview."""
    todo = [measure]
    used = set()
    fields = set()
    while todo:
        current = todo.pop()
        if current.id in used:
            continue
        used.add(current.id)
        for binding in current.operands.values():
            if binding.kind == "measure":
                todo.append(catalog[binding.target])
            else:
                fields.add(binding.target)
    return fields


def current_revisions(result, catalog):
    return all(
        (key == result.measure_id and not rev and key not in catalog)
        or (key in catalog and catalog[key].revision == rev)
        for key, rev in result.dependencies
    )


def summarize(op, values):
    valid = [v for v in values if v is not None]
    if op == "count":
        return len(valid)
    if not valid:
        return None
    if op == "sum":
        return sum(valid, Decimal(0))
    if op == "avg":
        return sum(valid, Decimal(0)) / len(valid)
    if op == "min":
        return min(valid)
    if op == "max":
        return max(valid)
    raise ValueError(op)


def evaluate(
    catalog,
    key,
    rows,
    *,
    keys=(),
    source_revision="",
    scope="",
    partial=False,
    preview=False,
    revisions=None,
    grain=False,
):
    """Compute each node only once at its declared level, keeping the detail keys."""
    validate(catalog)
    root = catalog[key]
    identities = tuple(
        tuple(r.get(k) for k in keys) if keys else (i,) for i, r in enumerate(rows)
    )
    if (
        not grain
        and keys
        and (
            any(None in k for k in identities)
            or len({tuple((type(v), v) for v in k) for k in identities}) != len(rows)
        )
    ):
        raise ValueError("grain")
    cache = {}
    used = {}
    counts = {}

    def counted(m, operand, row, evaluated):
        # COUNT(field) counts non-null inputs, including text and empty strings.
        # COUNT(expression) counts actual results, never a failed calculation.
        if operand[0] == "name":
            binding = m.operands[operand[1]]
            if binding.kind != "measure":
                if rows[row][binding.target] is not None:
                    return Decimal(1), ""
                return None, "null"
        return (Decimal(1), "") if not evaluated[1] else evaluated

    def calc(id, i):
        if (id, i) in cache:
            return cache[id, i]
        m = catalog[id]
        used[id] = m.revision

        def walk(t, j):
            op = t[0]
            if op == "number":
                return t[1], ""
            if op == "name":
                b = m.operands[t[1]]
                if b.kind == "measure":
                    return calc(b.target, j)
                if b.revision and (revisions or {}).get(b.target) != b.revision:
                    raise ValueError("stale · " + b.target)
                if b.target not in rows[j]:
                    raise ValueError(b.target)
                v = rows[j][b.target]
                if v is None:
                    if m.missing == "error":
                        raise ValueError(b.target)
                    return (Decimal(0), "") if m.missing == "zero" else (None, "null")
                if v == "":
                    return None, "empty"
                number = to_number(v)
                if number is None:
                    return None, "invalid"
                return Decimal(number), ""
            if op == "rows":
                return Decimal(len(rows)), ""
            if op in AGGREGATES:
                args = [walk(t[1], x) for x in range(len(rows))]
                if op == "count":
                    states = [counted(m, t[1], n, v) for n, v in enumerate(args)]
                    if id == key and t == parse(m.expression):
                        counts.update(enumerate(states))
                    return Decimal(sum(not s for _, s in states)), ""
                v = summarize(op, [a for a, _ in args])
                return (
                    (v, "")
                    if v is not None
                    else (None, "empty" if not args else "excluded")
                )
            left, err = walk(t[1], j)
            if op in (ast.UAdd, ast.USub):
                return (None, err) if err else (left if op == ast.UAdd else -left, "")
            if op == "round":
                if err:
                    return None, err
                return left.quantize(Decimal(1).scaleb(-t[2]), rounding=m.rounding), ""
            right, error = walk(t[2], j)
            if op == ast.Div and (error or right == 0):
                return None, "denominator"
            if err or error:
                return None, err or error
            return OPS[op](left, right), ""

        with decimal.localcontext() as ctx:
            ctx.prec = m.precision
            ctx.rounding = m.rounding
            ctx.Emax, ctx.Emin = 2048, -2048
            try:
                result = walk(parse(m.expression), i)
            except decimal.DecimalException:
                result = (None, "invalid")
        cache[id, i] = result
        return result

    with decimal.localcontext() as ctx:
        ctx.prec = root.precision
        ctx.rounding = root.rounding
        if root.level == "row":
            details = tuple((k, *calc(key, i)) for i, k in enumerate(identities))
            if root.aggregation == "count":
                tree = parse(root.expression)
                details = tuple(
                    (k, *counted(root, tree, n, (v, s)))
                    for n, (k, v, s) in enumerate(details)
                )
            value = summarize(root.aggregation, [x for _, x, _ in details])
            reason = "" if value is not None else ("empty" if not rows else "excluded")
        else:
            value, reason = calc(key, None)

            def detail(i, k):
                if i in counts:
                    return k, *counts[i]
                args = [
                    calc(b.target, i)
                    for b in root.operands.values()
                    if b.kind == "measure" and catalog[b.target].level == "row"
                ]
                if not args:
                    args = [
                        (
                            rows[i].get(b.target),
                            "" if rows[i].get(b.target) is not None else "null",
                        )
                        for b in root.operands.values()
                        if b.kind != "measure"
                    ]
                return k, None, (args[0][1] if args and all(s for _, s in args) else "")

            details = tuple(detail(i, k) for i, k in enumerate(identities))
    return Result(
        key,
        root.revision,
        source_revision or objects.digest(rows),
        value,
        reason,
        details,
        scope,
        partial,
        preview,
        tuple(sorted(used.items())),
    )


def all_measures(store, app_id, source=None, *, conn=None):
    return {
        k: Measure.model_validate(v)
        for k, v in objects.items(store, app_id, "measure", conn=conn).items()
        if source is None or v["source"] == source
    }


def dependents(catalog, id):
    result = {id}
    for _ in range(len(catalog)):
        more = {
            m.id
            for m in catalog.values()
            if any(
                b.kind == "measure" and b.target in result for b in m.operands.values()
            )
        }
        if more <= result:
            break
        result.update(more)
    return result - {id}


def consumers(store, app_id, measure_id, *, conn=None):
    """Include saved tasks and generated objects alongside the native editors."""
    for kind in ("task", "workbook", "runtime"):
        for record in objects.items(store, app_id, kind, conn=conn).values():
            if (
                record.get("metric") == measure_id
                or measure_id in record.get("measures", {}).values()
                or measure_id in record.get("metrics", {}).values()
            ):
                yield record.get("name") or f"{kind} · {record['id'][:10]}"


def save(store, app_id, m, fields, *, remove=False):
    with store.engine.begin() as conn:
        conn.exec_driver_sql("BEGIN IMMEDIATE")
        book = all_measures(store, app_id, m.source, conn=conn)
        if m.revision and (m.id not in book or book[m.id].revision != m.revision):
            raise ValueError("revision")
        if remove:
            from sqlalchemy import select

            from dbvisual.meta.models import definitions

            refs = (
                select(definitions.c.id)
                .where(
                    definitions.c.app_id == app_id,
                    definitions.c.queryspec_json.contains(m.id),
                )
                .limit(1)
            )
            if conn.scalar(refs) is not None or any(
                consumers(store, app_id, m.id, conn=conn)
            ):
                raise ValueError("dependency")
            book.pop(m.id)
        else:
            book[m.id] = m
        validate(book, {m.source: set(fields)})
        return Measure.model_validate(
            objects.replace(conn, app_id, "measure", m.model_dump(), remove=remove)
        )


def bind(expression, fields, book, original=None):
    """Resolve labels just once at authoring time. Persist references by identity."""
    result = {}
    for name in set(names(parse(expression))):
        if original and name in original.operands:
            result[name] = original.operands[name]
            continue
        candidates = [
            Binding(kind="measure", target=m.id)
            for m in book.values()
            if m.name == name
        ]
        candidates.extend(
            Binding(target=f) for f in fields if re.sub(r"\W", "_", f) == name
        )
        if len(candidates) != 1:
            raise ValueError(name)
        result[name] = candidates[0]
    return result
