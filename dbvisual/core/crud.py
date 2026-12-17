"""Generic, parametrized CRUD helpers.

Only the ``main_table`` of a query-spec is updatable; these helpers operate on a
single :class:`~sqlalchemy.Table` at a time. All statements use bound
parameters. ``save_master_detail`` runs a set of operations inside a single
transaction and rolls back on any error.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Any, Literal

from sqlalchemy import (
    Connection,
    Boolean,
    Date,
    DateTime,
    Engine,
    Float,
    JSON,
    Integer,
    LargeBinary,
    String,
    Text,
    Table,
    Time,
    and_,
    cast,
    delete,
    insert,
    select,
    type_coerce,
    update,
)
from sqlalchemy.sql.sqltypes import NullType

from dbvisual.core.events import CrudEvent, emit

OpKind = Literal["insert", "update", "delete"]


class ConflictError(RuntimeError):
    """Raised when an optimistic-locking guarded update matches 0 rows.

    Signals that the record changed (or was removed) after it was loaded, so the
    caller should reload and retry.
    """


@dataclass(slots=True)
class Operation:
    """A single write operation to be executed within a transaction.

    * ``insert``: ``values`` holds the row to add.
    * ``update``: ``pk_values`` locates the row, ``values`` holds the changes.
    * ``delete``: ``pk_values`` locates the row to remove.

    ``expected`` (update and delete, optional) adds the originally loaded values
    to the WHERE clause for optimistic locking. A guarded update that matches no
    row raises :class:`ConflictError`; inside a batch a delete that matches no
    row always does, because the caller asked to remove a record it had loaded.
    """

    kind: OpKind
    table: Table
    values: dict[str, Any] | None = None
    pk_values: dict[str, Any] | None = None
    expected: dict[str, Any] | None = None


def typed_values(table: Table, values: dict[str, Any]) -> dict[str, Any]:
    """Validate integers and booleans and convert ISO date/time text for writes.

    Values edited in the browser arrive as strings, while the drivers' bind
    processors for DATE/TIME/DATETIME columns require ``date``/``time``/
    ``datetime`` instances. Boolean text accepts TRUE/FALSE/1/0. Integer
    columns reject text and fractional values that are not whole numbers.
    Raises ``ValueError`` for invalid typed input.
    """
    result = dict(values)
    for key, value in values.items():
        kind = table.c[key].type
        if isinstance(kind, Integer) and value is not None:
            try:
                converted = int(value)
                if not isinstance(value, str) and converted != value:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                raise ValueError(f"{key} must be an integer.") from None
            result[key] = converted
            continue
        if isinstance(kind, Boolean) and isinstance(value, str):
            booleans = {"true": True, "false": False, "1": True, "0": False}
            if value.strip().lower() not in booleans:
                raise ValueError(f"{key} must be a boolean (TRUE, FALSE, 1 or 0).")
            result[key] = booleans[value.strip().lower()]
            continue
        if not isinstance(value, str):
            continue
        for sql_type, convert in ((DateTime, datetime), (Date, date), (Time, time)):
            if isinstance(kind, sql_type):
                result[key] = convert.fromisoformat(value) if value else None
                break
    return result


_typed_values = typed_values


def _time_texts(value: time) -> list[str]:
    """Every ISO spelling SQLite files use for one time of day.

    ``08:30``, ``08:30:00``, ``08:30:00.000`` and ``08:30:00.000000`` are the
    same instant written by different tools.
    """
    base = f"{value.hour:02d}:{value.minute:02d}:{value.second:02d}"
    digits = f"{value.microsecond:06d}"
    shortest = len(digits.rstrip("0"))
    texts = [f"{base}.{digits[:n]}" for n in range(max(shortest, 1), 7)]
    if value.microsecond == 0:
        texts.append(base)
        if value.second == 0:
            texts.append(base[:5])
    return texts


def _sqlite_temporal_texts(value: datetime | time) -> list[str]:
    """Stored text forms equal to ``value`` in a SQLite DATETIME/TIME column."""
    if isinstance(value, time):
        return _time_texts(value)
    day = f"{value.year:04d}-{value.month:02d}-{value.day:02d}"
    texts = [f"{day}{sep}{t}" for sep in " T" for t in _time_texts(value.time())]
    if value.time() == time():
        texts.append(day)  # a bare date read back as midnight
    return texts


def matching(
    conn: Connection, table: Table, values: dict[str, Any], *, guard: bool = True
) -> list[Any]:
    """Conditions selecting the row whose columns equal ``values``.

    Values are compared, not their stored text. SQLite keeps dates and times as
    text and SQLAlchemy writes ``08:30:00.000000``, so a plain ``=`` would not
    find a row another tool wrote as ``08:30:00``: an optimistic-locking guard
    on it reported a conflict that never happened. There the column's raw text
    is matched against every spelling of the value instead.
    """
    conditions = []
    sqlite = conn.dialect.name == "sqlite"
    for name, value in _typed_values(table, values).items():
        column = table.c[name]
        kind = column.type
        if guard and (
            isinstance(kind, NullType)
            or (isinstance(kind, JSON) and kind.__visit_name__ != "JSONB")
            or (conn.dialect.name == "oracle" and isinstance(kind, (Text, LargeBinary)))
            or (conn.dialect.name == "mssql" and (
                isinstance(kind, Text) or kind.__visit_name__ == "XML"
            ))
        ):
            continue
        if (
            sqlite
            and isinstance(value, (datetime, time))
            and value.tzinfo is None
            and isinstance(column.type, (DateTime, Time))
        ):
            texts = _sqlite_temporal_texts(value)
            conditions.append(type_coerce(column, String).in_(texts))
        elif isinstance(kind, Float) and value is not None:
            conditions.append(column == cast(value, kind))
        else:
            conditions.append(column == value)  # ``== None`` renders IS NULL
    return conditions


_matches = matching


def _pk_where(conn: Connection, table: Table, pk_values: dict[str, Any]):
    """Build a WHERE clause matching ``pk_values`` on ``table``."""
    if not pk_values:
        raise ValueError("pk_values must not be empty")
    if (
        set(pk_values) != {column.key for column in table.primary_key}
        or None in pk_values.values()
    ):
        raise ValueError("A complete primary key is required for a record write.")
    return and_(*_matches(conn, table, pk_values, guard=False))


def _changed_values(
    table: Table, values: dict[str, Any], expected: dict[str, Any] | None
) -> dict[str, Any]:
    """Typed ``values`` without the columns that still hold their loaded value.

    An editor submits every field of a record. Writing back the untouched ones
    would only restyle their stored text (and widen the write), so they are
    left alone; the guard on ``expected`` still covers them.
    """
    typed = _typed_values(table, values)
    if not expected:
        return typed
    loaded = _typed_values(table, expected)
    return {k: v for k, v in typed.items() if k not in loaded or loaded[k] != v}


def _exec_insert(conn: Connection, table: Table, values: dict[str, Any]) -> Any:
    """Insert ``values`` into ``table``; return the primary key when available."""
    _ensure_writable(table)
    fields = {
        k: v
        for k, v in _typed_values(table, values).items()
        if v is not None
        or (table.c[k].default is None and table.c[k].server_default is None)
    }
    stmt = insert(table).values(**fields)
    if conn.dialect.name == "duckdb" and len(table.primary_key):
        return conn.execute(stmt.returning(*table.primary_key)).one()
    result = conn.execute(stmt)
    try:
        return result.inserted_primary_key
    except Exception:  # pragma: no cover - driver dependent
        return None


def _exec_update(
    conn: Connection,
    table: Table,
    pk_values: dict[str, Any],
    values: dict[str, Any],
    expected: dict[str, Any] | None = None,
) -> int:
    """Update the row identified by ``pk_values``; return affected row count.

    When ``expected`` is given, its column/value pairs are added to the WHERE
    clause (optimistic locking guard) and only the values that differ from it
    are written. If nothing differs, the row is just checked to be unchanged.
    """
    _ensure_writable(table)
    conditions = [_pk_where(conn, table, pk_values)]
    conditions.extend(_matches(conn, table, expected or {}))
    changed = _changed_values(table, values, expected)
    if not changed:
        found = conn.execute(
            select(*table.primary_key).where(and_(*conditions))
        ).first()
        return 0 if found is None else 1
    stmt = update(table).where(and_(*conditions)).values(**changed)
    if conn.dialect.name == "duckdb":
        return len(conn.execute(stmt.returning(*table.primary_key)).all())
    result = conn.execute(stmt)
    return result.rowcount


def _exec_delete(
    conn: Connection, table: Table, pk_values: dict[str, Any], expected=None
) -> int:
    """Delete the row identified by ``pk_values``; return affected row count."""
    _ensure_writable(table)
    stmt = delete(table).where(
        _pk_where(conn, table, pk_values), *_matches(conn, table, expected or {})
    )
    if conn.dialect.name == "duckdb":
        return len(conn.execute(stmt.returning(*table.primary_key)).all())
    result = conn.execute(stmt)
    return result.rowcount


def _ensure_writable(table: Table) -> None:
    if table.info.get("read_only"):
        raise ValueError("Database views are read-only.")


def insert_record(
    engine: Engine, table: Table, values: dict[str, Any], *, before_commit=None
) -> Any:
    """Insert a single row and return its primary key (if the driver reports one)."""
    with engine.begin() as conn:
        result = _exec_insert(conn, table, values)
        if before_commit:
            before_commit(result)
    emit(
        CrudEvent(
            "created",
            table.name,
            dict(values),
            engine.get_execution_options().get("dbvisual_definition_id"),
        )
    )
    return result


def update_record(
    engine: Engine,
    table: Table,
    pk_values: dict[str, Any],
    values: dict[str, Any],
    expected: dict[str, Any] | None = None,
    *,
    before_commit=None,
) -> int:
    """Update the row matching ``pk_values`` and return the affected row count.

    ``expected`` (optional) enables optimistic locking: the update also matches
    on the supplied original values and raises :class:`ConflictError` if no row
    is affected (the record changed since it was loaded).
    """
    with engine.begin() as conn:
        affected = _exec_update(conn, table, pk_values, values, expected)
        if expected is not None and affected == 0:
            raise ConflictError(
                "The record was modified by someone else: reload and retry."
            )
        if before_commit and affected != 0:
            before_commit(None)
    if affected != 0:
        emit(
            CrudEvent(
                "updated",
                table.name,
                {**pk_values, **values},
                engine.get_execution_options().get("dbvisual_definition_id"),
            )
        )
    return affected


def delete_record(
    engine: Engine, table: Table, pk_values: dict[str, Any], expected=None
) -> int:
    """Delete the row matching ``pk_values`` and return the affected row count."""
    with engine.begin() as conn:
        affected = _exec_delete(conn, table, pk_values, expected)
        if expected is not None and affected == 0:
            raise ConflictError("Record changed or already removed.")
    if affected != 0:
        emit(
            CrudEvent(
                "deleted",
                table.name,
                dict(pk_values),
                engine.get_execution_options().get("dbvisual_definition_id"),
            )
        )
    return affected


def _apply(conn: Connection, op: Operation) -> Any:
    """Dispatch a single :class:`Operation` on an open connection."""
    if op.kind == "insert":
        if op.values is None:
            raise ValueError("insert operation requires 'values'")
        return _exec_insert(conn, op.table, op.values)
    if op.kind == "update":
        if op.pk_values is None or op.values is None:
            raise ValueError("update operation requires 'pk_values' and 'values'")
        if not op.values:
            # Nothing to write on this row, but dependent rows are about to be
            # saved against it: confirm it still exists as it was loaded.
            conditions = [_pk_where(conn, op.table, op.pk_values)]
            conditions.extend(_matches(conn, op.table, op.expected or {}))
            if (
                conn.execute(select(*op.table.primary_key).where(*conditions)).first()
                is None
            ):
                raise ConflictError("Master record is no longer available.")
            return 0
        affected = _exec_update(conn, op.table, op.pk_values, op.values, op.expected)
        if op.expected is not None and affected == 0:
            raise ConflictError(
                "The record was modified by someone else: reload and retry."
            )
        return affected
    if op.kind == "delete":
        if op.pk_values is None:
            raise ValueError("delete operation requires 'pk_values'")
        affected = _exec_delete(conn, op.table, op.pk_values, op.expected)
        if affected == 0:
            raise ConflictError("Record changed or already removed.")
        return affected
    raise ValueError(f"Unknown operation kind: {op.kind!r}")  # pragma: no cover


def save_master_detail(
    engine: Engine,
    master_op: Operation,
    detail_ops: list[Operation],
    *,
    link: Callable[[Any, list[Operation]], None] | None = None,
    before_commit: Callable[[list[Any]], None] | None = None,
    verify: Callable[[Connection], None] | None = None,
) -> list[Any]:
    """Execute the master and detail operations in a single transaction.

    The master operation runs first, then each detail operation, all inside one
    ``engine.begin()`` block. Any exception rolls back the entire transaction so
    the database is never left in a partially updated state.

    ``link`` (optional) is called with ``(master_result, detail_ops)`` after the
    master runs but before the details, letting the caller propagate a freshly
    generated master primary key into the detail operations (e.g. FK values on
    new detail rows). It runs inside the same transaction.

    Returns the list of per-operation results (master first, then details).
    """
    results: list[Any] = []
    with engine.begin() as conn:
        master_result = _apply(conn, master_op)
        results.append(master_result)
        if link is not None:
            link(master_result, detail_ops)
        for op in detail_ops:
            results.append(_apply(conn, op))
        if verify:
            verify(conn)
        if before_commit:
            before_commit(results)
    # Emit events only after the whole transaction commits successfully.
    for op, result in zip((master_op, *detail_ops), results, strict=True):
        if op.kind == "insert" or result != 0:
            event = _event_for_op(op)
            event.definition_id = engine.get_execution_options().get(
                "dbvisual_definition_id"
            )
            emit(event)
    return results


def _event_for_op(op: Operation) -> CrudEvent:
    """Map an :class:`Operation` to its post-commit :class:`CrudEvent`."""
    if op.kind == "insert":
        return CrudEvent("created", op.table.name, dict(op.values or {}))
    if op.kind == "update":
        return CrudEvent(
            "updated", op.table.name, {**(op.pk_values or {}), **(op.values or {})}
        )
    return CrudEvent("deleted", op.table.name, dict(op.pk_values or {}))
