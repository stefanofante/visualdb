"""Helpers of the Database page: CSV import/export and AI-proposed DDL.

UI-agnostic and testable.

CSV import
    A CSV carries no types, so columns are inferred as ``integer`` (every
    non-empty value is a canonical 32-bit integer) or ``text``. Codes with
    leading zeros stay text. The importer can mark one column as primary key;
    without a key the new table can be browsed but its rows cannot be edited or
    paged, because nothing identifies a single row.

AI DDL
    The assistant's answer is only ever a proposal: it is checked to be a single
    ``CREATE TABLE`` and handed back for human review, never executed here.
"""

from __future__ import annotations

import csv
import io
from typing import Any

import sqlglot
from sqlalchemy import Column, Engine, MetaData, Table, select
from sqlglot import exp
from sqlglot.errors import SqlglotError

from dbvisual.app.ai.provider import HttpClient, ddl_system_prompt, get_provider
from dbvisual.app.exports import neutralize_formula
from dbvisual.core.introspect import get_primary_key, list_tables
from dbvisual.core.schema_ddl import ColumnSpec, TableSpec, compose_create_table

# Rows fetched and written per round trip when exporting a table.
_EXPORT_BATCH = 5000

_SQLGLOT_DIALECT = {"postgresql": "postgres", "mssql": "tsql", "mariadb": "mysql"}


def rows_from_csv(text: str) -> tuple[list[str], list[list[str]]]:
    """Parse CSV ``text`` into ``(header, rows)``.

    Raises ``ValueError`` for duplicate column names or a row whose length
    differs from the header. An empty header cell is named ``col<N>``.
    """
    reader = csv.reader(io.StringIO(text))
    data = list(reader)
    if not data:
        return [], []
    header = [name or f"col{i + 1}" for i, name in enumerate(data[0])]
    if not header or len(set(header)) != len(header):
        raise ValueError("CSV column names must be unique.")
    for line, row in enumerate(data[1:], 2):
        if len(row) != len(header):
            raise ValueError(
                f"CSV row {line} has {len(row)} fields; expected {len(header)}."
            )
    return header, data[1:]


def _looks_int(values: list[str]) -> bool:
    """True when every non-empty value is the canonical text of a 32-bit integer.

    ``007`` or ``+5`` do not round-trip through ``int`` and keep the column text,
    which preserves postal codes and similar identifiers.
    """
    seen = False
    for v in values:
        if v == "":
            continue
        seen = True
        try:
            n = int(v)
            if str(n) != v.strip() or not -(2**31) <= n < 2**31:
                return False
        except ValueError:
            return False
    return seen


def infer_columns(header: list[str], rows: list[list[str]]) -> list[ColumnSpec]:
    """Infer column specs from a CSV header and its rows (integer or text)."""
    specs: list[ColumnSpec] = []
    for i, name in enumerate(header):
        column_values = [r[i] for r in rows if i < len(r)]
        ctype = "integer" if _looks_int(column_values) else "text"
        specs.append(ColumnSpec(name=name or f"col{i + 1}", type=ctype))
    return specs


def primary_key_candidates(header: list[str], rows: list[list[str]]) -> list[str]:
    """Columns whose values are all present and distinct (usable as a key)."""
    candidates = []
    for i, name in enumerate(header):
        values = [row[i] for row in rows]
        if rows and all(values) and len(set(values)) == len(values):
            candidates.append(name)
    return candidates


def csv_create_table_ddl(
    dialect: Any, table: str, text: str, primary_key: str | None = None
) -> tuple[str, list[str]]:
    """Compose the CREATE TABLE DDL inferred from a CSV; return ``(sql, header)``.

    ``primary_key`` names the column to declare as primary key. It must be one
    of :func:`primary_key_candidates`, otherwise the load would fail midway.
    """
    header, rows = rows_from_csv(text)
    if not header:
        raise ValueError("CSV is empty.")
    columns = infer_columns(header, rows)
    if primary_key is not None:
        if primary_key not in primary_key_candidates(header, rows):
            raise ValueError(
                f"Column {primary_key!r} cannot be the primary key: it has empty "
                "or repeated values."
            )
        for column in columns:
            if column.name == primary_key:
                column.primary_key = True
                column.nullable = False
                if column.type == "text":
                    # MySQL and SQL Server cannot index an unbounded text column.
                    column.length = max(
                        255, *(len(row[header.index(primary_key)]) for row in rows)
                    )
    spec = TableSpec(name=table, columns=columns)
    return compose_create_table(dialect, spec), header


def insert_csv_rows(conn, name: str, csv_text: str) -> None:
    """Insert the CSV's rows into the just-created table ``name`` on ``conn``."""
    header, rows = rows_from_csv(csv_text)
    specs = infer_columns(header, rows)
    table = Table(name, MetaData(), *(Column(h) for h in header))
    if rows:
        records = [
            {
                col.name: (int(v) if v else None) if col.type == "integer" else v
                for col, v in zip(specs, row, strict=True)
            }
            for row in rows
        ]
        conn.execute(table.insert(), records)


def table_to_csv(engine: Engine, table: Table, *, for_spreadsheet: bool = False) -> str:
    """Render every row of ``table`` to CSV text.

    By default values are written as stored, so the file can be imported again.
    ``for_spreadsheet=True`` prefixes text that a spreadsheet would run as a
    formula (see :mod:`dbvisual.app.exports`); that file is for reading.

    Rows are fetched in batches rather than all at once; the resulting text is
    still built in memory, which bounds this export to tables that fit there.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    with engine.connect() as conn:
        result = conn.execution_options(yield_per=_EXPORT_BATCH).execute(select(table))
        writer.writerow(list(result.keys()))
        for batch in result.partitions():
            if for_spreadsheet:
                writer.writerows(
                    [neutralize_formula(value) for value in row] for row in batch
                )
            else:
                writer.writerows(batch)
    return buffer.getvalue()


def schema_for_ddl_prompt(metadata: MetaData) -> dict[str, list[str]]:
    """What the DDL assistant is told about the database: tables and their keys.

    A new table only needs the existing table names and primary-key columns to
    declare foreign keys, so the other column names are not sent.
    """
    return {table: get_primary_key(metadata, table) for table in list_tables(metadata)}


def ensure_create_table(sql: str, dialect: str | None = None) -> None:
    """Raise ``ValueError`` unless ``sql`` is exactly one ``CREATE TABLE``.

    The "Create table" assistant must not come back with a ``DROP``, an
    ``ALTER`` or several statements, whatever the model was asked or told.
    """
    try:
        trees = sqlglot.parse(sql, read=_SQLGLOT_DIALECT.get(dialect or "", dialect))
    except SqlglotError as exc:
        raise ValueError("The assistant's answer is not valid SQL.") from exc
    tree = trees[0] if len(trees) == 1 else None
    if (
        not isinstance(tree, exp.Create)
        or (tree.args.get("kind") or "").upper() != "TABLE"
        or tree.find(exp.Select, exp.Insert, exp.Delete, exp.Update, exp.Drop)
    ):
        raise ValueError(
            "The assistant did not return a single CREATE TABLE statement. "
            "Rephrase the description and try again."
        )


def generate_ddl_via_ai(
    provider: str,
    api_key: str,
    model: str,
    prompt: str,
    schema: dict[str, list[str]],
    dialect: str,
    http: HttpClient | None = None,
) -> str:
    """Ask the LLM to propose DDL for review (never executed here)."""
    llm = get_provider(
        provider, api_key, model, http=http, system=ddl_system_prompt(dialect)
    )
    return llm.generate_sql(prompt, schema)
