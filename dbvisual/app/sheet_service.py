"""Sheet orchestration: the DB-facing logic behind an editable Sheet.

This module is UI-agnostic (no NiceGUI imports) so it can be unit tested in
isolation. SQL is built and executed only by ``dbvisual.core``.

A *Sheet* is a saved definition (``kind='sheet'``) whose ``queryspec_json`` holds
a :class:`SheetSpec` — a query-spec plus the id of the connection it runs on.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import json
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import Engine, MetaData, Table

from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.database_files import existing_database_path
from dbvisual.core.resources import verified_file
from dbvisual.app.validation import FieldRule, SubmitRule
from dbvisual.core.compiler import compile_select
from dbvisual.core.connections import FILE_DIALECTS, ConnectionConfig, build_engine
from dbvisual.core.crud import (
    ConflictError,
    Operation,
    save_master_detail,
    typed_values,
)
from dbvisual.core.introspect import get_primary_key, reflect_schema
from dbvisual.core.introspect import resolve_table as get_table
from dbvisual.core.queryspec import QuerySpec

__all__ = [
    "ConflictError",
    "SheetColumn",
    "SheetSpec",
    "SheetView",
    "apply_batch",
    "build_operations",
    "build_view",
    "clear_engine_cache",
    "column_types",
    "config_from_connection",
    "get_table",
    "load_rows",
    "main_guard",
    "main_key",
    "main_values",
    "release_engines",
    "resolve_engine",
]


from dbvisual.app.publications import OutputRef

class SheetSpec(BaseModel):
    """Persisted shape of a sheet definition: a query-spec bound to a connection."""

    connection_id: int
    spec: QuerySpec
    # Pass the local identity to PostgreSQL for row-level security policies.
    # Ignored on other databases.
    rls: bool = False
    # Text columns whose cell holds attachment metadata (files live on disk).
    attachment_fields: list[str] = Field(default_factory=list)
    # Per-field cell validation; save is refused while any cell fails.
    rules: dict[str, FieldRule] = Field(default_factory=dict)
    submit_rules:list[SubmitRule]=Field(default_factory=list)
    # Computed columns: field -> expression over the row (see ``app/formula``).
    formulas: dict[str, str] = Field(default_factory=dict)
    bindings:dict[str,OutputRef]=Field(default_factory=dict)
    # Pinned totals row: field -> aggregate over the loaded, searched rows.
    totals: dict[str, Literal["sum", "avg", "count"]] = Field(default_factory=dict)
    # Named analyses (charts, statistics, calculated columns) of this sheet.
    analyses: list[AnalysisSpec] = Field(default_factory=list)

    def to_json(self) -> str:
        """Serialize to the JSON string stored in ``definitions.queryspec_json``."""
        return self.model_dump_json()

    @classmethod
    def from_json(cls, raw: str) -> SheetSpec:
        """Rebuild a :class:`SheetSpec` from its stored JSON."""
        return cls.model_validate_json(raw)


@dataclass(slots=True, frozen=True)
class SheetColumn:
    """A single grid column resolved from the query-spec."""

    field: str  # key used in row data (alias or column name)
    header: str  # display header
    table: str  # source table
    column: str  # actual column name in ``table``
    editable: bool  # True only for writable main-table, non-PK columns


@dataclass(slots=True)
class SheetView:
    """Resolved presentation of a sheet: columns, PK fields and main table."""

    main_table: str
    columns: list[SheetColumn] = field(default_factory=list)
    pk_fields: list[str] = field(default_factory=list)
    assigned_keys: set[str] = field(default_factory=set)

    def writable_fields(self, inserting: bool = False) -> set[str]:
        """Fields the user may type into; a new row also accepts assigned keys.

        ``assigned_keys`` are primary-key fields the database does not generate
        (no autoincrement or default): they must be entered once, on insert.
        """
        fields = self.editable_fields
        return fields | self.assigned_keys if inserting else fields

    @property
    def field_to_column(self) -> dict[str, str]:
        """Map field key -> main-table column name (main-table columns only)."""
        return {c.field: c.column for c in self.columns if c.table == self.main_table}

    @property
    def editable_fields(self) -> set[str]:
        """Set of field keys that may be written back to the database."""
        return {c.field for c in self.columns if c.editable}


def config_from_connection(
    connection: dict[str, Any],
    password: str | None,
    session_settings: dict[str, str] | None = None,
    encryption_key: str | None = None,
) -> ConnectionConfig:
    """Build a :class:`ConnectionConfig` from a stored connection row + password."""
    database = connection.get("database")
    # ``:memory:`` only reaches this point from rows written by older versions
    # or by tests; the connection dialog no longer saves it.
    file = None
    if connection["dialect"] in FILE_DIALECTS and "canonical" in connection and not connection["canonical"] and database and database != ":memory:":
        existing_database_path(database)
        raise ValueError(tr("workspace.unverified"))
    if database and database != ":memory:" and connection["dialect"] in FILE_DIALECTS:
        database = existing_database_path(database)
        file = verified_file(connection)
    return ConnectionConfig(
        must_exist=True,
        read_only=bool(file and file.read_only),
        file_stamp=file.stamp if file else None,
        dialect=connection["dialect"],
        host=connection.get("host"),
        port=connection.get("port"),
        database=database,
        username=connection.get("username"),
        password=password,
        query=connection.get("options") or {},
        session_settings=session_settings or {},
        encryption_key=encryption_key,
    )


# One engine (connection pool) and one reflected schema per saved connection and
# set of session settings. The key holds no credentials; the stored signature is
# a digest of the connection row and its secrets, so editing the connection or
# rotating a password replaces the cached engine on next use.
_engine_cache: dict[tuple[int, tuple], tuple[bytes, Engine, MetaData]] = {}


def resolve_engine(
    connection, password, *, refresh=False, session_settings=None, encryption_key=None, table=None
):
    """Return ``(engine, reflected metadata)`` for a saved connection.

    ``refresh=True`` rebuilds the engine and reflects the schema again (used by
    the builders and the Database page, where the schema may just have changed).
    Session settings are part of the cache key because they are applied when a
    pooled connection is opened: an engine built for one RLS identity must never
    serve another.
    """
    key = (int(connection["id"]), tuple(sorted((session_settings or {}).items())), table)
    config = config_from_connection(
        connection, password, session_settings, encryption_key
    )
    signature = sha256(
        json.dumps([{k: connection.get(k) for k in (
            "resource_id", "database", "dialect", "host", "username", "port", "schemas", "options"
        )}, config.file_stamp, config.read_only, password, encryption_key], sort_keys=True).encode()
    ).digest()
    cached = _engine_cache.get(key)
    if cached and not refresh and cached[0] == signature:
        return cached[1], cached[2]
    engine = build_engine(config)
    try:
        if table:
            from dbvisual.core.introspect import reflect_table
            metadata = reflect_table(engine, table, connection.get("schemas"))
        else:
            metadata = reflect_schema(engine, schemas=connection.get("schemas"))
        if config.read_only:
            for item in metadata.tables.values():
                item.info["read_only"] = True
    except Exception:
        engine.dispose()
        raise
    if cached:
        cached[1].dispose()
    _engine_cache[key] = signature, engine, metadata
    return engine, metadata


def resolve_saved_engine(connection, secrets, **options):
    """:func:`resolve_engine` with the password and file passphrase looked up."""
    cid = connection["id"]
    dialect = connection["dialect"]
    # Plain SQLite has no credentials. In particular, do not start a system
    # keyring backend on its first read. DuckDB may use an encrypted file.
    password = None if dialect in FILE_DIALECTS else secrets.get_password(cid)
    key = secrets.get_secret(f"enckey:{cid}") if dialect in {"sqlcipher", "duckdb"} else None
    return resolve_engine(
        connection,
        password,
        encryption_key=key,
        **options,
    )


def release_engines(connection_id: int) -> None:
    """Close the pooled connections of one saved connection.

    Used when its database is closed on the Database page, so that a database
    file is no longer held open and can be moved, copied or replaced. An editor
    still open on that connection simply connects again at its next query.
    """
    for key in [key for key in _engine_cache if key[0] == connection_id]:
        _engine_cache.pop(key)[1].dispose()


def clear_engine_cache() -> None:
    """Dispose every cached engine (after a connection or identity change)."""
    for _, engine, _ in _engine_cache.values():
        engine.dispose()
    _engine_cache.clear()


def build_view(spec: QuerySpec, metadata: MetaData) -> SheetView:
    """Resolve a :class:`SheetView` from a query-spec and reflected metadata.

    Main-table columns are editable except primary-key columns (needed to locate
    rows but never edited). Columns coming from related tables are read-only.
    """
    table = get_table(metadata, spec.main_table)
    pk_cols = (
        set()
        if table.info.get("read_only")
        else set(get_primary_key(metadata, spec.main_table))
    )
    assigned_keys = set()
    columns: list[SheetColumn] = []
    pk_fields: list[str] = []
    for col in spec.columns:
        field_key = col.alias or col.name
        is_main = col.table == spec.main_table
        is_pk = is_main and col.name in pk_cols
        columns.append(
            SheetColumn(
                field=field_key,
                header=col.alias or col.name,
                table=col.table,
                column=col.name,
                editable=is_main
                and not is_pk
                and bool(pk_cols)
                and getattr(table.c.get(col.name), "computed", None) is None,
            )
        )
        if is_pk:
            pk_fields.append(field_key)
            key = table.c[col.name]
            if (
                key is not table.autoincrement_column
                and key.computed is None
                and key.default is None
                and key.server_default is None
            ):
                assigned_keys.add(field_key)
    return SheetView(
        main_table=spec.main_table,
        columns=columns,
        pk_fields=pk_fields,
        assigned_keys=assigned_keys,
    )


def main_values(
    view: SheetView, table: Table, record: dict[str, Any], *, inserting: bool = False
) -> dict[str, Any]:
    """The main-table columns an editor may write for ``record``, typed.

    Related (lookup) fields and, except on insert, primary-key fields are left
    out. Date and time text is converted for the column type (``ValueError`` if
    it is not ISO text).
    """
    columns = view.field_to_column
    return typed_values(
        table,
        {columns[f]: record[f] for f in view.writable_fields(inserting) if f in record},
    )


def main_key(view: SheetView, table: Table, record: dict[str, Any]) -> dict[str, Any]:
    """The primary key of ``record`` as ``{column: typed value}``."""
    columns = view.field_to_column
    return typed_values(table, {columns[f]: record[f] for f in view.pk_fields})


def main_guard(
    view: SheetView,
    table: Table,
    record: dict[str, Any],
    original: dict[str, Any],
) -> dict[str, Any]:
    """Optimistic-locking guard: the loaded values of the editable fields submitted."""
    columns = view.field_to_column
    return typed_values(
        table,
        {
            columns[f]: original[f]
            for f in view.editable_fields
            if f in record and f in original
        },
    )


def column_types(metadata: MetaData, view: SheetView) -> dict[str, str]:
    """Map each field of ``view`` to the SQL type text of its column."""
    by_table: dict[str, dict[str, str]] = {}
    types: dict[str, str] = {}
    for col in view.columns:
        if col.table not in by_table:
            by_table[col.table] = {
                c.name: str(c.type) for c in get_table(metadata, col.table).columns
            }
        types[col.field] = by_table[col.table].get(col.column, "")
    return types


def load_rows(
    engine: Engine, metadata: MetaData, spec: QuerySpec
) -> tuple[list[str], list[dict[str, Any]]]:
    """Compile + execute the query-spec and return ``(field_keys, rows)``."""
    stmt = compile_select(spec, metadata, {})
    with engine.connect() as conn:
        result = conn.execute(stmt)
        fields = list(result.keys())
        rows = [dict(r) for r in result.mappings()]
    return fields, rows


def build_operations(
    view: SheetView,
    table: Table,
    *,
    inserts: list[dict[str, Any]],
    updates: list[dict[str, Any]],
    deletes: list[dict[str, Any]],
    update_originals: list[dict[str, Any]] | None = None,
) -> list[Operation]:
    """Translate dirty grid rows into ordered core :class:`Operation` objects.

    Rows are keyed by grid *field*. Only editable main-table fields are written;
    related (lookup) fields are always ignored. Order is deletes → updates →
    inserts so re-used primary keys do not collide.

    When ``update_originals`` is given (parallel to ``updates``), each update
    carries an ``expected`` guard built from the original values of the row's
    editable columns, enabling optimistic locking in the core. The core writes
    only the values that differ from that guard.
    """

    # Date and time text typed in the browser becomes date/time objects in
    # these helpers, so every later comparison (review dialog, conflict check,
    # guard) compares like with like. Raises ValueError for non-ISO text.
    def pk_of(row: dict[str, Any]) -> dict[str, Any]:
        return main_key(view, table, row)

    def values_of(row: dict[str, Any], inserting=False) -> dict[str, Any]:
        return main_values(view, table, row, inserting=inserting)

    if update_originals is not None and len(update_originals) != len(updates):
        raise ValueError(
            tr("sheet_service.each_updated_row_requires_its_original_values_00fbd5")
        )
    ops: list[Operation] = []
    for row in deletes:
        ops.append(
            Operation(
                kind="delete",
                table=table,
                pk_values=pk_of(row),
                expected=values_of(row),
            )
        )
    for idx, row in enumerate(updates):
        values = values_of(row)
        expected: dict[str, Any] | None = None
        if update_originals is not None:
            original = update_originals[idx]
            # Guard on the original values of the changed editable columns.
            expected = main_guard(view, table, row, original)
        ops.append(
            Operation(
                kind="update",
                table=table,
                pk_values=pk_of(
                    update_originals[idx] if update_originals is not None else row
                ),
                values=values,
                expected=expected,
            )
        )
    for row in inserts:
        ops.append(
            Operation(kind="insert", table=table, values=values_of(row, inserting=True))
        )
    return ops


def apply_batch(engine: Engine, ops: list[Operation], *, before_commit=None) -> None:
    """Apply all operations in a single transaction (rollback on any error)."""
    if not ops:
        return
    save_master_detail(engine, ops[0], ops[1:], before_commit=before_commit)
