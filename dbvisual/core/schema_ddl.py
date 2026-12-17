"""Multi-dialect DDL composition and execution.

Schema mutation is a **deliberate write channel**, separate from the read-only
report path (``ensure_readonly``). Every helper here follows a two-step model:

1. ``compose_*`` returns the exact SQL text for the user to review.
2. ``execute_ddl`` runs a reviewed statement inside a transaction.

Composition never executes anything; the UI must obtain explicit confirmation
(double confirmation for destructive operations) before calling ``execute_ddl``.

MySQL/MariaDB and Oracle commit implicitly around DDL, so on those servers a
rollback cannot undo a ``CREATE TABLE``; ``execute_ddl`` takes an ``undo_sql``
compensation for that case.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    MetaData,
    Numeric,
    Time,
    String,
    Text,
    Table,
)
from sqlalchemy.engine import Engine
from sqlalchemy.engine.interfaces import Dialect
from sqlalchemy.schema import CreateTable
from sqlalchemy.types import TypeEngine

# Logical type -> factory producing a SQLAlchemy generic type (compiles per dialect).
_LOGICAL_TYPES: dict[str, Any] = {
    "text": lambda length: String(length) if length else Text(),
    "integer": lambda length: Integer(),
    "bigint": lambda length: BigInteger(),
    "decimal": lambda length: Numeric(),  # with a length: see ``_sa_type``
    "float": lambda length: Float(),
    "boolean": lambda length: Boolean(),
    "date": lambda length: Date(),
    "timestamp": lambda length: DateTime(),
    "time": lambda length: Time(),
}

# Dialects whose ALTER TABLE cannot ADD/DROP a foreign key constraint.
_NO_ALTER_FK = {"sqlite", "duckdb"}


# Dialects that commit implicitly around DDL: a failed follow-up step cannot be
# rolled back together with the statement that preceded it.
_IMPLICIT_COMMIT_DDL = {"mysql", "mariadb", "oracle"}

logger = logging.getLogger("dbvisual.schema_ddl")


class DDLNotSupported(RuntimeError):
    """Raised when an operation is not supported on the target dialect."""


class DDLError(RuntimeError):
    """Base class for a reviewed statement that did not complete."""


class DDLPermissionError(DDLError):
    """The database rejected the statement (invalid SQL or missing privileges)."""


class DDLFollowUpError(DDLError):
    """The statement ran, but the step that followed it (loading rows) failed.

    ``object_kept`` is ``True`` when the schema change could not be undone and
    is still present in the database.
    """

    def __init__(self, message: str, *, object_kept: bool) -> None:
        super().__init__(message)
        self.object_kept = object_kept


@dataclass(slots=True)
class ColumnSpec:
    """A column definition for DDL composition."""

    name: str
    type: str = "text"  # a key of _LOGICAL_TYPES
    length: int | None = None  # text: characters; decimal: total digits
    nullable: bool = True
    primary_key: bool = False
    scale: int | None = None  # decimal: digits after the decimal separator


@dataclass(slots=True)
class ForeignKeySpec:
    """A foreign-key relation for DDL composition."""

    column: str
    ref_table: str
    ref_column: str
    name: str | None = None
    additional: tuple[tuple[str, str], ...] = ()

    @property
    def pairs(self):
        return ((self.column, self.ref_column), *self.additional)


@dataclass(slots=True)
class TableSpec:
    """A table definition for ``compose_create_table``."""

    name: str
    columns: list[ColumnSpec] = field(default_factory=list)
    foreign_keys: list[ForeignKeySpec] = field(default_factory=list)


def logical_types() -> list[str]:
    """Return the supported logical type names."""
    return list(_LOGICAL_TYPES)


def _sa_type(spec: ColumnSpec) -> TypeEngine[Any]:
    try:
        factory = _LOGICAL_TYPES[spec.type]
    except KeyError as exc:
        raise DDLNotSupported(f"Unknown logical type: {spec.type!r}") from exc
    if spec.type == "decimal" and spec.length:
        # A declared precision and scale: the digits written are the digits kept.
        return Numeric(spec.length, spec.scale or 0)
    return factory(spec.length)


def _compile_type(dialect: Dialect, spec: ColumnSpec) -> str:
    return dialect.type_compiler_instance.process(_sa_type(spec))


def compose_create_table(dialect: Dialect, table: TableSpec) -> str:
    """Compose a ``CREATE TABLE`` statement (with inline PK and FKs)."""
    from sqlalchemy import ForeignKeyConstraint

    md = MetaData()
    tbl = Table(
        table.name,
        md,
        *(
            Column(
                c.name,
                _sa_type(c),
                primary_key=c.primary_key,
                nullable=c.nullable and not c.primary_key,
                autoincrement=False if dialect.name == "duckdb" else "auto",
                quote=True if dialect.name == "duckdb" else None,
            )
            for c in table.columns
        ),
    )
    for fk in table.foreign_keys:
        remote = md.tables.get(fk.ref_table)
        if remote is None:
            remote = Table(fk.ref_table, md)
        for _, name in fk.pairs:
            if name not in remote.c and remote is not tbl:
                remote.append_column(Column(name, Integer))
        tbl.append_constraint(
            ForeignKeyConstraint(
                [tbl.c[column] for column, _ in fk.pairs],
                [remote.c[name] for _, name in fk.pairs],
                name=fk.name,
            )
        )
    return str(CreateTable(tbl).compile(dialect=dialect)).strip()


def compose_drop_table(dialect: Dialect, table: str) -> str:
    """Compose a ``DROP TABLE`` statement (destructive)."""
    return f"DROP TABLE {dialect.identifier_preparer.quote(table)}"


def compose_add_column(dialect: Dialect, table: str, column: ColumnSpec) -> str:
    """Compose an ``ALTER TABLE ... ADD COLUMN`` statement."""
    coltype = _compile_type(dialect, column)
    null = "" if column.nullable else " NOT NULL"
    quote = dialect.identifier_preparer.quote
    add = "ADD" if dialect.name in {"oracle", "mssql"} else "ADD COLUMN"
    return f"ALTER TABLE {quote(table)} {add} {quote(column.name)} {coltype}{null}"


def compose_drop_column(dialect: Dialect, table: str, column: str) -> str:
    """Compose an ``ALTER TABLE ... DROP COLUMN`` statement (destructive).

    Note: very old SQLite (< 3.35) lacks native DROP COLUMN and needs a
    table-rebuild; modern SQLite and DuckDB support it directly.
    """
    quote = dialect.identifier_preparer.quote
    return f"ALTER TABLE {quote(table)} DROP COLUMN {quote(column)}"


def compose_add_foreign_key(dialect: Dialect, table: str, fk: ForeignKeySpec) -> str:
    """Compose an ``ALTER TABLE ... ADD CONSTRAINT ... FOREIGN KEY`` statement."""
    if dialect.name in _NO_ALTER_FK:
        raise DDLNotSupported(
            f"{dialect.name}: adding a FK via ALTER is not supported "
            "(recreate the table with an inline FK)."
        )
    name = fk.name or f"fk_{table}_{fk.column}"
    q = dialect.identifier_preparer.quote
    return (
        f"ALTER TABLE {q(table)} ADD CONSTRAINT {q(name)} "
        f"FOREIGN KEY ({', '.join(q(c) for c, _ in fk.pairs)}) "
        f"REFERENCES {q(fk.ref_table)}({', '.join(q(c) for _, c in fk.pairs)})"
    )


def compose_drop_foreign_key(dialect: Dialect, table: str, constraint: str) -> str:
    """Compose an ``ALTER TABLE ... DROP CONSTRAINT`` statement (destructive)."""
    if dialect.name in _NO_ALTER_FK:
        raise DDLNotSupported(
            f"{dialect.name}: removing a FK via ALTER is not supported."
        )
    q = dialect.identifier_preparer.quote
    kind = "FOREIGN KEY" if dialect.name in {"mysql", "mariadb"} else "CONSTRAINT"
    return f"ALTER TABLE {q(table)} DROP {kind} {q(constraint)}"


def compose_rename_table(dialect: Dialect, table: str, new_name: str) -> str:
    """Compose a rename-table statement (dialect dependent)."""
    q = dialect.identifier_preparer.quote
    if dialect.name == "mssql":
        table_literal = q(table).replace("'", "''")
        name_literal = new_name.replace("'", "''")
        return f"EXEC sp_rename N'{table_literal}', N'{name_literal}', 'OBJECT'"
    return f"ALTER TABLE {q(table)} RENAME TO {q(new_name)}"


# Operations considered destructive -> require double confirmation in the UI.
DESTRUCTIVE = {"drop_table", "drop_column", "drop_foreign_key"}


def execute_ddl(
    engine: Engine, sql: str, *, after_ddl=None, undo_sql: str | None = None
) -> None:
    """Execute a reviewed DDL statement, then ``after_ddl(conn)``, in one transaction.

    This is the deliberate write channel; it does **not** go through
    ``ensure_readonly``.

    * The statement itself fails -> :class:`DDLPermissionError`; nothing changed.
    * ``after_ddl`` fails -> :class:`DDLFollowUpError`. Where DDL is
      transactional the statement is rolled back with it. Where DDL commits
      implicitly, ``undo_sql`` (e.g. the matching ``DROP TABLE``) is run as
      compensation; without it, or if it fails too, the error reports that the
      object was kept.
    """
    statement_ran = False
    try:
        with engine.begin() as conn:
            # pysqlite begins a transaction lazily and not before DDL, so a
            # CREATE TABLE would otherwise be committed ahead of the row load.
            driver_connection: Any = conn.connection.driver_connection
            if conn.dialect.name == "sqlite" and not driver_connection.in_transaction:
                conn.exec_driver_sql("BEGIN")
            conn.exec_driver_sql(sql)
            statement_ran = True
            if after_ddl:
                after_ddl(conn)
    except Exception as exc:
        if not statement_ran:
            raise DDLPermissionError(
                "The database rejected the statement. Check the SQL and that this "
                f"user may change the schema: {exc}"
            ) from exc
        kept = engine.dialect.name in _IMPLICIT_COMMIT_DDL
        if kept and undo_sql:
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql(undo_sql)
                kept = False
            except Exception:
                logger.exception("Could not undo a schema change after a failed load")
        outcome = (
            "The schema change is still in the database; remove it before retrying."
            if kept
            else "The schema change was undone."
        )
        from dbvisual.core.rowstream import Cancelled

        reason = (
            "The load was cancelled."
            if isinstance(exc, Cancelled)
            else f"The statement ran but loading the data failed: {exc}."
        )
        raise DDLFollowUpError(f"{reason} {outcome}", object_kept=kept) from exc
