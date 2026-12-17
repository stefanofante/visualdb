"""Opt-in sample rows for disconnected installations. No SQL or database file is imported."""

from __future__ import annotations

import math
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import sqlalchemy as sa

from dbvisual.app.definitions import parse_specification
from dbvisual.core.resources import inspect_file
from dbvisual.meta.models import bindings, connections

MAX_ROWS = 200
MAX_FIELDS = 128
MAX_TABLES = 32
SENSITIVE = re.compile(
    r"(?i)(?:password|passwd|secret|token|key[_-]?material|api[_-]?key|credential|private[_-]?key|authorization|cookie)"
)
TYPES = {
    "str": sa.Text,
    "int": sa.Integer,
    "float": sa.Float,
    "Decimal": sa.Numeric,
    "bool": sa.Boolean,
    "date": sa.Date,
    "time": sa.Time,
    "datetime": sa.DateTime,
}


def structure(payload):
    from dbvisual.app.packages import queries

    if len(payload["connections"]) != 1:
        raise ValueError("sample source")
    tables = {}
    for d in payload["definitions"]:
        model = parse_specification(d["kind"], d["body"])
        if getattr(model, "rls", False) or any(
            q.filters or q.params for q in queries(model)
        ):
            raise ValueError("filtered source")
        for name, spec in d["schema"].items():
            if (
                spec["read_only"]
                or not spec["primary"]
                or not name
                or len(name) > 200
                or "\0" in name
                or name.lower().startswith("sqlite_")
            ):
                raise ValueError("table")
            item = tables.setdefault(name, {"primary": spec["primary"], "columns": {}})
            if item["primary"] != spec["primary"]:
                raise ValueError("inconsistent key")
            for key, shape in spec["columns"].items():
                if (
                    not key
                    or len(key) > 200
                    or "\0" in key
                    or SENSITIVE.search(key)
                    or item["columns"].get(key, shape) != shape
                ):
                    raise ValueError("column")
                family, nullable, scale, length, precision = shape
                if (
                    family not in TYPES
                    or type(nullable) is not bool
                    or any(
                        v is not None and (type(v) is not int or v < 0 or v > 65535)
                        for v in (scale, length, precision)
                    )
                ):
                    raise ValueError("type")
                item["columns"][key] = shape
    if not 0 < len(tables) <= MAX_TABLES:
        raise ValueError("tables")
    for item in tables.values():
        if (
            not set(item["primary"]) <= item["columns"].keys()
            or len(item["columns"]) > MAX_FIELDS
        ):
            raise ValueError("key")
    return tables


def decode(v, shape):
    kind, nullable, _, _, _ = shape
    if v is None and nullable:
        return None
    if kind == "float" and type(v) is float and math.isfinite(v):
        return v
    if kind == "int" and type(v) is int and -(2**63) <= v < 2**63:
        return v
    if kind == "bool" and type(v) is bool:
        return v
    if type(v) is str and len(v) <= 8192:
        if kind == "str":
            return v
        if kind == "Decimal" and re.fullmatch(
            r"-?\d{1,38}(?:\.\d{1,38})?(?:E[+-]?\d{1,2})?", v
        ):
            return Decimal(v)
        if kind in ("date", "datetime", "time"):
            return {"date": date, "time": time, "datetime": datetime}[
                kind
            ].fromisoformat(v)
    raise ValueError("sample value")


def checked(payload):
    tables = structure(payload)
    data = payload["sample"]
    if not isinstance(data, dict) or data.keys() != tables.keys():
        raise ValueError("tables")
    result = {}
    for name, spec in tables.items():
        fields = spec["columns"]
        rows = data[name]
        if not isinstance(rows, list) or len(rows) > MAX_ROWS:
            raise ValueError("length")
        result[name] = []
        for row in rows:
            if not isinstance(row, dict) or row.keys() != fields.keys():
                raise ValueError("shape")
            decoded = {k: decode(v, fields[k]) for k, v in row.items()}
            if any(decoded[key] is None for key in spec["primary"]):
                raise ValueError("null key")
            result[name].append(decoded)
    return result


def capture(state, payload):
    from dbvisual.app.packages import LIMIT, encode
    from dbvisual.app.sheet_service import resolve_saved_engine

    tables = structure(payload)
    source = state.store.get_connection(payload["connections"][0])
    if not source or source["dialect"] != "sqlite":
        raise ValueError("SQLite")
    engine, meta = resolve_saved_engine(source, state.secrets, refresh=True)
    data = {}
    with engine.connect() as conn:
        if not conn.connection.driver_connection.in_transaction:
            conn.exec_driver_sql("BEGIN")
        for name, spec in tables.items():
            table = meta.tables[name]
            if table.info.get("read_only") or any(
                c.computed is not None for c in table.columns
            ):
                raise ValueError("table")
            names = list(spec["columns"])
            q = (
                sa.select(*(table.c[k] for k in names))
                .order_by(*table.primary_key.columns)
                .limit(MAX_ROWS + 1)
            )
            rows = data[name] = []
            for row in conn.execute(q).mappings():
                if len(rows) >= MAX_ROWS:
                    raise ValueError("length")
                values = {}
                for k, v in row.items():
                    if isinstance(v, (datetime, date, time)):
                        v = v.isoformat()
                    elif isinstance(v, Decimal):
                        v = str(v)
                    decode(v, spec["columns"][k])
                    values[k] = v
                rows.append(values)
            if len(encode(data)) > LIMIT:
                raise ValueError("size")
    return data


def column_type(shape):
    family, _, scale, length, precision = shape
    if family == "str" and length is not None:
        return sa.String(length)
    if family == "Decimal":
        return sa.Numeric(precision, scale)
    return TYPES[family]()


def materialize(path, payload):
    data = checked(payload)
    meta = sa.MetaData()
    for name, spec in structure(payload).items():
        cols = [
            sa.Column(k, column_type(s), nullable=s[1], quote=True)
            for k, s in spec["columns"].items()
        ]
        sa.Table(
            name, meta, *cols, sa.PrimaryKeyConstraint(*spec["primary"]), quote=True
        )
    engine = sa.create_engine(
        sa.URL.create("sqlite", database=str(path)), poolclass=sa.pool.NullPool
    )
    try:
        with engine.begin() as conn:
            meta.create_all(conn)
            for name, rows in data.items():
                table = meta.tables[name]
                if rows:
                    conn.execute(table.insert(), rows)
                actual = [
                    dict(r)
                    for r in conn.execute(
                        sa.select(table).order_by(*table.primary_key.columns)
                    ).mappings()
                ]
                if actual != rows:
                    raise ValueError("sample roundtrip")
            reflected = sa.MetaData()
            reflected.reflect(conn)
        return reflected
    finally:
        engine.dispose()


@contextmanager
def prepare(store, payload):
    """Own only a new randomly named file. No destination path is accepted."""
    folder = Path(store.engine.url.database).resolve().parent
    fd, raw = tempfile.mkstemp(suffix=".sqlite", prefix="sample-", dir=folder)
    os.close(fd)
    path = Path(raw)
    try:
        meta = materialize(path, payload)
        file = inspect_file(path)
        row = dict(
            id=secrets.randbits(52) + 1,
            name=path.stem,
            dialect="sqlite",
            database=str(path),
            resource_id=secrets.token_hex(16),
            read_only=False,
            canonical=file.path,
            stamp=file.stamp,
        )
        yield row, meta
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def register(conn, row):
    conn.execute(
        connections.insert().values(
            **{k: row[k] for k in ("id", "name", "dialect", "database")}
        )
    )
    conn.execute(
        bindings.insert().values(
            connection_id=row["id"],
            resource_id=row["resource_id"],
            canonical=row["canonical"],
            stamp=row["stamp"],
        )
    )
