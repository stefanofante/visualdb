"""Bounded comparisons. A reviewed row operation is re-derived before committing."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, Inexact, localcontext

import sqlalchemy as sa
from pydantic import BaseModel, Field

from dbvisual.app.excel_import import _fits, destination
from dbvisual.core.comparison import compare, numeric
from dbvisual.core.crud import Operation, save_master_detail
from dbvisual.meta.objects import digest


class Rule(BaseModel):
    left: str
    right: str
    key: bool = False
    absolute: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    relative: Decimal = Field(default=Decimal(0), ge=0, allow_inf_nan=False)
    unit: str = ""
    # Multiply an observed value by this factor to express it in reference units.
    factor: Decimal = Field(default=Decimal(1), gt=0, allow_inf_nan=False,
                            max_digits=38, decimal_places=18)

    def convert(self, value, *, to_reference):
        if self.factor == 1 or value is None:
            return value
        if not numeric(value):
            raise ValueError("unit")
        x = Decimal(str(value))
        if not x.is_finite() or not self.factor.is_finite() or self.factor <= 0:
            raise ValueError("unit")
        with localcontext() as ctx:
            ctx.prec = max(76, len(x.as_tuple().digits) + 80)
            ctx.traps[Inexact] = True
            try:
                return x * self.factor if to_reference else x / self.factor
            except ArithmeticError as exc:
                raise ValueError("unit") from exc


@dataclass
class Source:
    identity: str
    columns: dict
    keys: list
    rows: list
    partial: bool = False
    writable: bool = False
    table: object = None
    engine: object = None
    filters: dict = field(default_factory=dict)
    read_at: str = field(
        default_factory=lambda: (
            datetime.now().astimezone().isoformat(timespec="milliseconds")
        )
    )

    @property
    def signature(self):
        return digest(
            [
                self.identity,
                self.columns,
                self.keys,
                self.filters,
                self.partial,
                self.writable,
                sorted(
                    repr(sorted((k, type(v).__name__, repr(v)) for k, v in r.items()))
                    for r in self.rows
                ),
            ]
        )

    def info(self):
        return {
            "source": self.identity,
            "columns": self.columns,
            "keys": self.keys,
            "partial": self.partial,
            "time": self.read_at,
            "filters": self.filters,
            "count": len(self.rows),
            "revision": self.signature,
        }


def read(engine, table, *, label="", writable=False, cancel=None, limit=25000):
    if not 0 < limit <= 50000:
        raise ValueError("limit")
    rows = []
    columns = {
        c.name: {
            "type": str(c.type),
            "nullable": c.nullable,
            "primary": c.primary_key,
            "references": sorted(f.target_fullname for f in c.foreign_keys),
        }
        for c in table.c
    }
    keys = [c.name for c in table.primary_key]
    with engine.connect() as conn:
        with conn.execute(sa.select(table).limit(limit + 1)) as result:
            for batch in result.mappings().partitions(250):
                if cancel:
                    cancel.check()
                rows.extend(map(dict, batch))
    return Source(
        f"{label} · {table.fullname} · {destination(engine)}",
        columns,
        keys,
        rows[:limit],
        len(rows) > limit,
        bool(writable and keys and not table.info.get("read_only")),
        table,
        engine,
    )


def typed(x):
    if numeric(x):
        d = Decimal(str(x))
        if not d.is_finite():
            raise ValueError("non-finite")
        return "number", d
    return type(x).__name__, x


def index(rows, names, conversions=None):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(
            typed(conversions[name].convert(row[name], to_reference=True))
            if conversions else typed(row[name]) for name in names
        )
        groups[key].append(row)
    return groups


@dataclass
class Difference:
    status: str
    key: tuple
    left: dict | None
    right: dict | None
    changes: list = field(default_factory=list)
    multiplicity: tuple = (1, 1)


@dataclass
class Result:
    left: Source
    right: Source
    rules: list
    differences: list
    schema: dict
    revision: str

    @property
    def counts(self):
        return Counter(r.status for r in self.differences)

    def export(self):
        return json.dumps(
            {
                "reference": self.left.info(),
                "observed": self.right.info(),
                "rules": [r.model_dump(mode="json") for r in self.rules],
                "schema": self.schema,
                "counts": self.counts,
                "differences": [asdict(x) for x in self.differences],
            },
            default=str,
            allow_nan=False,
            ensure_ascii=False,
            indent=2,
        ).encode()


def reconcile(left, right, rules, cancel=None):
    if not rules:
        raise ValueError("fields")
    names = []
    keys = []
    for source, side in ((left, "left"), (right, "right")):
        fields = [getattr(r, side) for r in rules]
        if len(set(fields)) != len(rules) or set(fields) - source.columns.keys():
            raise ValueError(side)
        names.append(fields)
        keys.append([getattr(r, side) for r in rules if r.key])
    schema = {
        "reference": [k for k in left.columns if k not in names[0]],
        "observed": [k for k in right.columns if k not in names[1]],
        "different": [
            [r.left, r.right, left.columns[r.left], right.columns[r.right]]
            for r in rules
            if r.left != r.right or left.columns[r.left] != right.columns[r.right]
        ],
    }
    revision = digest(
        [left.signature, right.signature, [r.model_dump(mode="json") for r in rules]]
    )
    a = index(left.rows, keys[0] or names[0])
    b = index(right.rows, keys[1] or names[1], {r.right: r for r in rules})
    items = []
    for k in sorted(a.keys() | b.keys(), key=repr):
        if cancel:
            cancel.check()
        x = a.get(k, [])
        y = b.get(k, [])
        row = x[0] if x else None
        other = y[0] if y else None
        values = tuple(v[1] for v in k)
        diff = Difference("same", values, row, other, multiplicity=(len(x), len(y)))
        if not keys[0]:
            if len(x) != len(y):
                diff.status = "multiplicity"
        elif None in values:
            diff.status = "null"
        elif len(x) > 1 or len(y) > 1:
            diff.status = "duplicate"
        elif not row or not other:
            diff.status = (
                "partial"
                if left.partial or right.partial
                else "left"
                if row
                else "right"
            )
        else:
            for r in rules:
                u, v = row[r.left], other[r.right]
                try:
                    converted = r.convert(v, to_reference=True)
                    check = compare(u, converted, r.absolute, r.relative)
                    if r.factor != 1 and u is not None and not numeric(u):
                        raise ValueError("unit")
                except ValueError:
                    diff.status = "unresolved"
                    diff.changes.append({"field": r.left, "target": r.right,
                                         "reference": u, "observed": v, "factor": r.factor,
                                         "unit": r.unit, "status": "unit"})
                    continue
                if check.status == "match" and (check.delta is None or not check.delta):
                    continue
                status = "within" if check.status == "match" else check.status
                diff.changes.append(
                    {
                        "field": r.left,
                        "target": r.right,
                        "reference": u,
                        "observed": v,
                        "factor": r.factor,
                        "converted": converted,
                        "difference": check.delta,
                        "limit": check.tolerance,
                        "status": status,
                        "unit": r.unit,
                    }
                )
                if status in ("type", "non-finite"):
                    diff.status = "unresolved"
                elif diff.status != "unresolved" and (
                    status != "within" or diff.status == "same"
                ):
                    diff.status = "within" if status == "within" else "changed"
        items.append(diff)
    return Result(left, right, rules, items, schema, revision)


def operations(result, selection, reverse=False):
    reference, target = (
        (result.right, result.left) if reverse else (result.left, result.right)
    )
    mapping = {r.left if reverse else r.right: r for r in result.rules}

    def target_value(row, name):
        rule = mapping[name]
        raw = row[rule.right if reverse else rule.left]
        value = rule.convert(raw, to_reference=reverse)
        column = target.table.c[name]
        if value is not None and isinstance(column.type, sa.Integer):
            if not numeric(value) or int(value) != value:
                raise ValueError("integer")
            value = int(value)
        if isinstance(value, Decimal) and isinstance(column.type, sa.Float):
            candidate = float(value)
            if Decimal(str(candidate)) != value:
                raise ValueError("precision")
            value = candidate
        if isinstance(value, Decimal) and not isinstance(column.type, sa.Numeric):
            raise ValueError("type")
        if isinstance(column.type, sa.Numeric) and not isinstance(column.type, sa.Float) and numeric(value):
            value = Decimal(str(value))
        if not _fits(value, column, target.engine.dialect.name):
            raise ValueError("capacity")
        return value
    keys = [getattr(r, "left" if reverse else "right") for r in result.rules if r.key]
    if (
        not target.writable
        or not keys
        or target.table is None
        or target.partial
        or reference.partial
        or set(keys) != set(target.keys)
        or any(result.counts[k] for k in ("null", "duplicate"))
    ):
        raise ValueError("key")
    if len(set(selection)) != len(selection) or not selection:
        raise ValueError("selection")
    ops = []
    for i in selection:
        if not 0 <= i < len(result.differences):
            raise ValueError("selection")
        diff = result.differences[i]
        if diff.status not in {"left", "right", "changed"}:
            raise ValueError(diff.status)
        src, dst = (diff.right, diff.left) if reverse else (diff.left, diff.right)
        if dst is None:
            op = Operation(
                "insert",
                target.table,
                values={name: target_value(src, name) for name in mapping},
            )
        else:
            pk = {k: dst[k] for k in keys}
            if src is None:
                if (
                    reference.table is None
                    or reference.filters
                    or reference.table.info.get("read_only")
                ):
                    raise ValueError("partial")
                op = Operation("delete", target.table, pk_values=pk, expected=dst)
            else:
                changes = {
                    c["field" if reverse else "target"]
                    for c in diff.changes
                    if c["status"] == "different"
                }
                if not changes or changes.intersection(keys):
                    raise ValueError("fields")
                op = Operation(
                    "update",
                    target.table,
                    values={k: target_value(src, k) for k in changes},
                    pk_values=pk,
                    expected=dst,
                )
        ops.append(op)
    return ops


def apply(
    reviewed, selection, reload, *, reverse=False, delete=False, before_commit=None
):
    fresh = reload()
    if fresh.revision != reviewed.revision:
        raise ValueError("revision")
    ops = operations(fresh, selection, reverse)
    if not delete and any(o.kind == "delete" for o in ops):
        raise ValueError("delete")
    engine = (fresh.left if reverse else fresh.right).engine

    def verify(conn):
        # Affected row counts cannot detect coercion, a trigger rewriting a value
        # or a later operation reverting an earlier one. Check before commit.
        for op in ops:
            values = op.values or {}
            key = op.pk_values or {c.name: values[c.name] for c in op.table.primary_key}
            stmt = sa.select(op.table).where(*(op.table.c[k] == v for k, v in key.items()))
            actual = conn.execute(stmt).mappings().one_or_none()
            if op.kind == "delete":
                if actual is not None:
                    raise ValueError("revision")
            elif actual is None or any(
                compare(value, actual[k]).status != "match"
                for k, value in {**key, **values}.items()
            ):
                raise ValueError("revision")

    return save_master_detail(
        engine, ops[0], ops[1:], before_commit=before_commit, verify=verify
    )
