"""Reflect DuckDB using its own catalog rather than PostgreSQL compatibility views.

duckdb-engine derives from SQLAlchemy's PostgreSQL dialect, whose reflection
queries ``pg_catalog`` views that DuckDB emulates only in part. Reading
``duckdb_columns()`` and ``duckdb_constraints()`` gives the real types, the
column order of composite keys and the defaults.
"""

from contextlib import nullcontext

from sqlalchemy import (
    Column,
    Connection,
    ForeignKeyConstraint,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    text,
)
from sqlalchemy.types import Numeric, UserDefinedType


class DuckType(UserDefinedType):
    """Retain the DuckDB spelling of nested and extension types."""

    cache_ok = True

    def __init__(self, name):
        self.name = name

    def get_col_spec(self, **kw):
        return self.name


class DuckDecimal(Numeric):
    """A DECIMAL column exchanged with the driver as ``decimal.Decimal``.

    duckdb-engine does not declare native decimal support, so SQLAlchemy's
    ``Numeric`` converts every value through ``float`` in both directions. A
    ``DECIMAL(38, 2)`` amount came back rounded to 16 digits. The DuckDB driver
    reads and binds ``Decimal`` itself; no conversion is wanted.
    """

    cache_ok = True

    def bind_processor(self, dialect):
        return None

    def result_processor(self, dialect, coltype):
        return None


def reflect_duckdb(engine, schema, metadata=None, *, only=None):
    """Return the ``MetaData`` of ``schema`` (default: the current schema)."""
    if metadata is None:
        metadata = MetaData()
    scope = "database_name = current_database() AND schema_name = coalesce(:schema, current_schema())"
    columns = text("""
        SELECT c.table_name, c.column_name, c.data_type, c.is_nullable,
               c.numeric_precision, c.numeric_scale, c.column_default, t.is_view
        FROM duckdb_columns() AS c JOIN (
            SELECT database_oid, schema_oid, table_oid, internal, false AS is_view FROM duckdb_tables()
            UNION ALL
            SELECT database_oid, schema_oid, view_oid AS table_oid, internal, true AS is_view FROM duckdb_views()
        ) AS t USING (database_oid, schema_oid, table_oid)
        WHERE c.database_name = current_database()
          AND c.schema_name = coalesce(:schema, current_schema()) AND NOT t.internal
          AND (:only IS NULL OR c.table_name = :only)
        ORDER BY c.table_name, c.column_index
    """)
    # Reuse an active transaction when an import or a calculation needs
    # to read its own changes before they become visible to other users.
    with nullcontext(engine) if isinstance(engine, Connection) else engine.connect() as conn:
        tables = {}
        for name, field, dtype, nullable, precision, scale, default, is_view in conn.execute(
            columns, {"schema": schema, "only": only}
        ):
            if name not in tables:
                tables[name] = Table(name, metadata, schema=schema, info={"read_only": is_view})
            cls = engine.dialect.ischema_names.get(dtype.lower())
            if dtype.startswith("DECIMAL"):
                sa_type = DuckDecimal(precision, scale)
            else:
                sa_type = cls() if cls else DuckType(dtype)
            tables[name].append_column(
                Column(
                    field,
                    sa_type,
                    nullable=nullable,
                    autoincrement=False,
                    quote=True,
                    server_default=text(default) if default is not None else None,
                )
            )
        keys = text(f"""
            SELECT table_name, constraint_type, constraint_column_names, referenced_table, referenced_column_names
            FROM duckdb_constraints() WHERE {scope} AND constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
              AND (:only IS NULL OR table_name = :only)
        """)
        for name, kind, fields, target, remote in conn.execute(
            keys, {"schema": schema, "only": only}
        ):
            if kind == "PRIMARY KEY":
                tables[name].append_constraint(PrimaryKeyConstraint(*fields))
            elif target in tables:
                tables[name].append_constraint(
                    ForeignKeyConstraint(fields, [tables[target].c[f] for f in remote])
                )
    return metadata
