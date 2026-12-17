"""Workbook mappings, typed validation, destination review and transactional load."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Literal

import sqlalchemy as sa
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field

from dbvisual.core.crud import _exec_update
from dbvisual.core.excel import Cell, rectangle
from dbvisual.core.schema_ddl import ColumnSpec, TableSpec, compose_create_table
from dbvisual.meta import objects


class Mapping(BaseModel):
    sheet: str
    region: str
    table: str = Field(min_length=1, max_length=120, pattern=r"^[^\x00.]+$")
    columns: dict[str, str] = Field(default_factory=dict)
    types: dict[str, str] = Field(default_factory=dict)
    units: dict[str, str] = Field(default_factory=dict)
    omit: list[int] = Field(default_factory=list)
    key: list[str] = Field(default_factory=list)
    mode: Literal["create", "append", "update"] = "create"
    references: dict[str, tuple[str, str]] = Field(default_factory=dict)
    errors: Literal["stop", "null"] = "stop"


@dataclass
class Load:
    mapping: Mapping
    columns: list[ColumnSpec]
    rows: list[dict]
    numbers: list[int]
    candidates: list[str]
    issues: list[str]
    preview: list[dict]
    ddl: str = ""
    before: dict = field(default_factory=dict)
    updates: int = 0
    unchanged: int = 0

    @property
    def inserted(self):
        return len(self.rows) - self.updates - self.unchanged


def convert(value, kind):
    if value is None:
        return None
    if kind == "text":
        return str(value)
    if kind == "bigint":
        d = Decimal(str(value))
        if not d.is_finite() or d != d.to_integral() or abs(d) > 2**63 - 1:
            raise ValueError("integer")
        return int(d)
    if kind == "decimal":
        d = Decimal(str(value))
        if not d.is_finite() or abs(d.adjusted()) > 38:
            raise ValueError("decimal")
        return d
    if kind == "boolean":
        if str(value).lower() not in ("1", "0", "true", "false"):
            raise ValueError("boolean")
        return str(value).lower() in ("1", "true")
    if kind in {"timestamp", "date", "time"}:
        cls = {"timestamp": dt.datetime, "date": dt.date, "time": dt.time}[kind]
        return cls.fromisoformat(str(value))
    raise ValueError(kind)


def suggest(values, dialect, kind=""):
    real = [v for v in values if v is not None]
    types = {type(v) for v in real}
    if not kind:
        if types and types <= {int, Decimal}:
            kind = (
                "bigint"
                if types == {int} and all(abs(v) < 2**63 for v in real)
                else "decimal"
            )
        else:
            kind = (
                {
                    dt.datetime: "timestamp",
                    dt.time: "time",
                    dt.date: "date",
                    bool: "boolean",
                }.get(next(iter(types)), "text")
                if len(types) == 1
                else "text"
            )
    if kind == "decimal":
        decimals = [convert(v, kind) for v in real]
        scale = max([max(0, -v.as_tuple().exponent) for v in decimals] + [0])
        width = max([v.adjusted() + 1 for v in decimals] + [1]) + scale
        if width > 38 or (
            dialect == "sqlite"
            and (width > 15 or any(Decimal(str(float(v))) != v for v in decimals))
        ):
            return "text", None, None
        return kind, width, scale
    return kind, None, None


def prepare(book, mapping, dialect, cancel=None):
    m = mapping.model_copy(deep=True)
    sheet = book.sheets[m.sheet]
    left, top, right, bottom = rectangle(m.region)
    if top == bottom or right - left > 511:
        raise ValueError(m.region)
    headers = {
        get_column_letter(c): sheet.cells.get(
            get_column_letter(c) + str(top), Cell()
        ).display.strip()
        or get_column_letter(c)
        for c in range(left, right + 1)
    }
    if not m.columns:
        m.columns = headers
    if set(m.columns) - set(headers):
        raise ValueError(m.region)
    labels = list(m.columns.values())
    if len({x.casefold() for x in labels}) != len(labels) or not all(
        n.strip() and len(n) <= 128 and "\x00" not in n for n in labels
    ):
        raise ValueError("columns")
    numbers = [r for r in range(top + 1, bottom + 1) if r not in m.omit]
    rows = [{} for _ in numbers]
    preview, issues, candidates, columns = [], [], [], []
    for letter, name in m.columns.items():
        if cancel:
            cancel.check()
        cells = [sheet.cells.get(letter + str(r), Cell()) for r in numbers]
        values = [c.value if c.status in {"value", "empty"} else None for c in cells]
        try:
            kind, width, scale = suggest(values, dialect, m.types.get(name, ""))
        except (ValueError, ArithmeticError):
            kind, width, scale = "text", None, None
            issues.append(name + " · type")
        m.types[name] = kind
        unit = re.search(r"\[([^\]]+)\]$", name)
        if unit:
            m.units.setdefault(name, unit.group(1))
        for i, (r, c, v) in enumerate(zip(numbers, cells, values, strict=True)):
            if cancel and i % 200 == 0:
                cancel.check()
            address = f"{m.sheet}!{letter}{r}"
            error = c.status if c.status in ("error", "uncached", "date") else ""
            try:
                stored = convert(v, kind)
            except (ValueError, ArithmeticError, OverflowError):
                stored = None
                error = kind
            rows[i][name] = stored
            if error:
                issues.append(f"{address} · {error}")
            if i < 6 or (error and len(preview) < 200):
                preview.append(
                    {
                        "cell": address,
                        "raw": c.raw,
                        "display": c.display,
                        "stored": str(stored) if stored is not None else "∅",
                        "type": kind,
                        "state": error or c.status,
                        "formula": c.formula,
                    }
                )
        values = [row[name] for row in rows]
        if (
            values
            and not any(v is None or v == "" for v in values)
            and len(set(values)) == len(values)
        ):
            candidates.append(name)
        key = name in m.key
        if (
            key
            and kind == "text"
            and dialect in {"mysql", "mariadb", "mssql", "oracle"}
        ):
            width = max(map(len, values), default=1)
            if width > 255:
                raise ValueError(name)
        columns.append(
            ColumnSpec(name, type=kind, length=width, scale=scale, primary_key=key)
        )
    if m.key:
        if set(m.key) - set(labels) or len(m.key) != len(set(m.key)):
            raise ValueError("key")
        seen = set()
        for row, n in zip(rows, numbers):
            key = tuple(row[k] for k in m.key)
            if key in seen or any(v is None or v == "" for v in key):
                raise ValueError(f"{m.sheet}!{n} · key {key}")
            seen.add(key)
    elif m.mode == "update":
        raise ValueError("key")
    if not numbers:
        raise ValueError(m.region)
    return Load(m, columns, rows, numbers, candidates, issues, preview)


def validate_links(loads):
    targets = {p.mapping.table: p for p in loads}
    if len(targets) != len(loads):
        raise ValueError("table")
    for p in loads:
        for column, (table, col) in p.mapping.references.items():
            parent = targets[table]
            if col not in parent.candidates:
                raise ValueError(col)
            keys = {r[col] for r in parent.rows}
            for r, n in zip(p.rows, p.numbers):
                if r[column] is not None and r[column] not in keys:
                    raise ValueError(
                        f"{p.mapping.sheet}!{n} · {column} → {table}.{col}"
                    )


def destination(engine):
    url = engine.url
    evidence = []
    if engine.dialect.name in {"sqlite", "duckdb"} and url.database not in (
        None,
        "",
        ":memory:",
    ):
        database = url.database
        if engine.dialect.name == "sqlite":
            with engine.connect() as conn:
                database = next(
                    row[2]
                    for row in conn.exec_driver_sql("PRAGMA database_list")
                    if row[1] == "main"
                )
        p = Path(database).resolve()
        s = p.stat()
        evidence = [str(p), s.st_dev, s.st_ino]
    return objects.digest(
        [url.drivername, url.host, url.port, url.username, url.database, evidence]
    )


def _table(conn, load):
    m = load.mapping
    cols = []
    for col in load.columns:
        if col.type == "decimal" and conn.dialect.name == "duckdb":
            from dbvisual.core.duckdb_catalog import DuckDecimal

            typ = DuckDecimal(col.length, col.scale)
        else:
            typ = {
                "bigint": sa.BigInteger,
                "text": sa.Text,
                "decimal": sa.Numeric(col.length, col.scale),
                "timestamp": sa.DateTime,
                "date": sa.Date,
                "time": sa.Time,
                "boolean": sa.Boolean,
            }[col.type]
        cols.append(
            sa.Column(
                col.name,
                typ,
                primary_key=col.primary_key,
                quote=True,
                autoincrement=False,
            )
        )
    return sa.Table(m.table, sa.MetaData(), *cols, quote=True)


def _inspect(conn, load, cancel):
    m = load.mapping
    if not sa.inspect(conn).has_table(m.table):
        if m.mode != "create":
            raise ValueError(m.table)
        return None, {}
    if m.mode == "create":
        raise ValueError(m.table)
    from dbvisual.core.introspect import reflect_table, resolve_table

    meta = reflect_table(conn.engine, m.table)
    table = resolve_table(meta, m.table)
    if table.info.get("read_only"):
        raise ValueError(m.table)
    pk = [c.name for c in table.primary_key]
    if m.mode == "update" and set(pk) != set(m.key):
        raise ValueError("key")
    for col in load.columns:
        if col.name not in table.c:
            raise ValueError(col.name)
        target = table.c[col.name]
        wanted = {
            "bigint": sa.Integer,
            "text": sa.String,
            "boolean": sa.Boolean,
            "decimal": sa.Numeric,
            "time": sa.Time,
            "timestamp": sa.DateTime,
            "date": sa.Date,
        }[col.type]
        if not isinstance(target.type, wanted) and not (
            col.type == "decimal" and "DECIMAL" in str(target.type)
        ):
            raise ValueError(col.name)
    before = {}
    if m.key:
        keys = [tuple(r[k] for k in m.key) for r in load.rows]
        for i in range(0, len(keys), 100):
            if cancel:
                cancel.check()
            conditions = [
                sa.and_(*(table.c[k] == v for k, v in zip(m.key, key)))
                for key in keys[i : i + 100]
            ]
            for r in conn.execute(
                sa.select(table).where(sa.or_(*conditions))
            ).mappings():
                k = tuple(r[c] for c in m.key)
                if k in before or m.mode == "append":
                    raise ValueError(str(k))
                before[k] = dict(r)
    shape = [(c.name, str(c.type), c.primary_key, c.nullable) for c in table.c]
    return shape, before


@dataclass
class Review:
    sha256: str
    target: str
    loads: list[Load]
    signature: str


def review(engine, book, mappings, cancel=None):
    loads = [prepare(book, m, engine.dialect.name, cancel) for m in mappings]
    validate_links(loads)
    stamps = []
    with engine.connect() as conn:
        for p in loads:
            m = p.mapping
            shape, p.before = _inspect(conn, p, cancel)
            if m.mode == "create":
                p.ddl = compose_create_table(
                    engine.dialect, TableSpec(m.table, p.columns)
                )
            for row in p.rows:
                old = p.before.get(tuple(row[k] for k in m.key))
                if old is not None:
                    if any(old[k] != v for k, v in row.items()):
                        p.updates += 1
                    else:
                        p.unchanged += 1
            stamps.append(
                [
                    shape,
                    p.ddl,
                    m.model_dump(),
                    p.rows,
                    sorted(map(repr, p.before.items())),
                ]
            )
    return Review(book.sha256, destination(engine), loads, objects.digest(stamps))


def apply(engine, book, plan, *, cancel=None, progress=None, batch_size=250):
    if batch_size < 1:
        raise ValueError("batch")
    if book.sha256 != plan.sha256 or destination(engine) != plan.target:
        raise ValueError("revision")
    check = review(engine, book, [p.mapping for p in plan.loads], cancel)
    if plan.signature != check.signature:
        raise ValueError("revision")
    completed = 0
    created = []
    try:
        with engine.begin() as conn:
            if conn.dialect.name == "sqlite":
                conn.exec_driver_sql("BEGIN IMMEDIATE")
            for load in check.loads:
                m = load.mapping
                if load.issues and m.errors != "null":
                    raise ValueError(load.issues[0])
                if cancel:
                    cancel.check()
                if load.ddl:
                    conn.exec_driver_sql(load.ddl)
                    created.append(m.table)
                table = _table(conn, load)
                for pos in range(0, len(load.rows), batch_size):
                    if cancel:
                        cancel.check()
                    inserts = []
                    batch = load.rows[pos : pos + batch_size]
                    for row in batch:
                        key = {k: row[k] for k in m.key}
                        before = load.before.get(tuple(key.values()))
                        if before is None:
                            inserts.append(row)
                        else:
                            original = {k: before[k] for k in row}
                            if _exec_update(conn, table, key, row, original) != 1:
                                raise ValueError("revision")
                    if inserts:
                        conn.execute(table.insert(), inserts)
                    completed += len(batch)
                    if progress:
                        progress(completed)
                    if cancel:
                        cancel.check()
    except Exception as exc:
        if engine.dialect.name in ("mysql", "mariadb", "oracle"):
            for name in reversed(created):
                try:
                    with engine.begin() as conn:
                        sa.Table(name, sa.MetaData(), quote=True).drop(conn)
                except Exception:
                    raise RuntimeError(name) from exc
        raise
    return completed
