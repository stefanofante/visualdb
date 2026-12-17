"""Bounded comparisons. A reviewed row operation is re-derived before committing."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from pydantic import BaseModel, Field

from dbvisual.app.excel_import import destination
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


def index(rows, names):
    groups = defaultdict(list)
    for row in rows:
        key = tuple(typed(row[name]) for name in names)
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
    b = index(right.rows, keys[1] or names[1])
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
                check = compare(u, v, r.absolute, r.relative)
                if check.status == "match" and (check.delta is None or not check.delta):
                    continue
                status = "within" if check.status == "match" else check.status
                diff.changes.append(
                    {
                        "field": r.left,
                        "target": r.right,
                        "reference": u,
                        "observed": v,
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
    mapping = {
        getattr(r, "left" if reverse else "right"): getattr(
            r, "right" if reverse else "left"
        )
        for r in result.rules
    }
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
                values={name: src[f] for name, f in mapping.items()},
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
                    values={k: src[mapping[k]] for k in changes},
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
    return save_master_detail(engine, ops[0], ops[1:], before_commit=before_commit)
