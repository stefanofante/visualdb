"""Helpers of the Database page: CSV import/export and AI-proposed DDL.

UI-agnostic and testable.

CSV import
    A CSV carries no types, so columns are inferred as ``integer`` (every
    non-empty value is a canonical 32-bit integer) or ``text``. Codes with
    leading zeros stay text. The importer can mark one column as primary key;
    without a key the new table can be browsed but its rows cannot be edited or
    paged, because nothing identifies a single row.

Large files
    A CSV is analysed and loaded by streaming over its text: nothing keeps a
    second copy of all rows. Rows are inserted in batches inside the import's
    transaction, and a table is exported to a file batch by batch. Both check a
    cancel token between batches; a cancelled import rolls back like any other
    failed load.

AI DDL
    The assistant's answer is only ever a proposal: it is checked to be a single
    ``CREATE TABLE`` and handed back for human review, never executed here.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import sqlglot
from sqlalchemy import Column, Engine, MetaData, Table, select
from sqlglot import exp
from sqlglot.errors import SqlglotError

from dbvisual.app.ai.provider import HttpClient, ddl_system_prompt, get_provider
from dbvisual.app.exports import neutralize_formula
from dbvisual.core.introspect import get_primary_key, list_tables
from dbvisual.core.rowstream import CancelToken, iter_batches
from dbvisual.core.schema_ddl import ColumnSpec, TableSpec, compose_create_table

# Rows fetched and written per round trip when exporting a table, and rows
# sent per INSERT batch when importing.
_EXPORT_BATCH = 5000
_IMPORT_BATCH = 5000

_SQLGLOT_DIALECT = {"postgresql": "postgres", "mssql": "tsql", "mariadb": "mysql"}


def rows_from_csv(text: str) -> tuple[list[str], list[list[str]]]:
    """Parse CSV ``text`` into ``(header, rows)``.

    Raises ``ValueError`` for duplicate column names or a row whose length
    differs from the header. An empty header cell is named ``col<N>``.
    """
    data = [row for _number, row in _csv_records(text)]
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


def _is_int_text(value: str) -> bool:
    """True for the canonical text of a 32-bit integer.

    ``007`` or ``+5`` do not round-trip through ``int`` and keep their column
    text, which preserves postal codes and similar identifiers.
    """
    try:
        number = int(value)
    except ValueError:
        return False
    return str(number) == value.strip() and -(2**31) <= number < 2**31


def _looks_int(values: list[str]) -> bool:
    """True when the column has a value and every non-empty one is an integer."""
    present = [v for v in values if v != ""]
    return bool(present) and all(_is_int_text(v) for v in present)


def _lines(text: str) -> Iterator[str]:
    """Yield the lines of ``text`` with their line endings, one at a time.

    ``io.StringIO`` would copy the whole text into a 4-bytes-per-character
    buffer (224 MB for a 56 MB file) and ``splitlines`` would build a million
    strings at once; slicing on demand keeps a single line alive.
    """
    start, size = 0, len(text)
    while start < size:
        end = text.find("\n", start)
        if end == -1:
            yield text[start:]
            return
        yield text[start : end + 1]
        start = end + 1


def _csv_records(text: str) -> Iterator[tuple[int, list[str]]]:
    """Yield ``(record number, fields)`` for every CSV record, header included.

    Lines keep their terminators, so a quoted field may span several lines.
    """
    yield from enumerate(csv.reader(_lines(text)), 1)


@dataclass
class CsvPlan:
    """What one pass over a CSV learned: columns, row count and usable keys."""

    header: list[str]
    columns: list[ColumnSpec]
    row_count: int
    key_candidates: list[str]


def analyze_csv(text: str, cancel: CancelToken | None = None) -> CsvPlan:
    """Read a CSV once and return its inferred columns and key candidates.

    Memory use is bounded by the distinct values of the columns that are still
    unique so far, not by a copy of all rows. Raises ``ValueError`` for an
    empty file, duplicate column names or a row of the wrong length.
    """
    records = _csv_records(text)
    first = next(records, None)
    if first is None:
        raise ValueError("CSV is empty.")
    header = [name or f"col{i + 1}" for i, name in enumerate(first[1])]
    if not header or len(set(header)) != len(header):
        raise ValueError("CSV column names must be unique.")
    width = len(header)
    seen_value = [False] * width  # a non-empty value was found
    all_int = [True] * width
    # Values seen per column, kept only while the column can still be a key.
    distinct: list[set[str] | None] = [set() for _ in header]
    row_count = 0
    for line, row in records:
        if len(row) != width:
            raise ValueError(f"CSV row {line} has {len(row)} fields; expected {width}.")
        row_count += 1
        if cancel and row_count % _IMPORT_BATCH == 0:
            cancel.check()
        for i, value in enumerate(row):
            values = distinct[i]
            if values is not None:
                if value == "" or value in values:
                    distinct[i] = None
                else:
                    values.add(value)
            if value == "":
                continue
            seen_value[i] = True
            if all_int[i] and not _is_int_text(value):
                all_int[i] = False
    columns = [
        ColumnSpec(
            name=name, type="integer" if seen_value[i] and all_int[i] else "text"
        )
        for i, name in enumerate(header)
    ]
    candidates = [
        name for i, name in enumerate(header) if row_count and distinct[i] is not None
    ]
    return CsvPlan(header, columns, row_count, candidates)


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
    dialect: Any,
    table: str,
    text: str,
    primary_key: str | None = None,
    plan: CsvPlan | None = None,
) -> tuple[str, list[str]]:
    """Compose the CREATE TABLE DDL inferred from a CSV; return ``(sql, header)``.

    ``primary_key`` names the column to declare as primary key. It must be one
    of the plan's key candidates, otherwise the load would fail midway. Pass
    the ``plan`` of an earlier :func:`analyze_csv` to avoid reading the text
    again.
    """
    plan = plan or analyze_csv(text)
    plan = CsvPlan(  # the caller's plan is not modified
        plan.header,
        [ColumnSpec(c.name, c.type) for c in plan.columns],
        plan.row_count,
        plan.key_candidates,
    )
    if primary_key is not None:
        if primary_key not in plan.key_candidates:
            raise ValueError(
                f"Column {primary_key!r} cannot be the primary key: it has empty "
                "or repeated values."
            )
        position = plan.header.index(primary_key)
        column = plan.columns[position]
        column.primary_key = True
        column.nullable = False
        if column.type == "text":
            # MySQL and SQL Server cannot index an unbounded text column.
            longest = max(
                len(row[position]) for line, row in _csv_records(text) if line > 1
            )
            column.length = max(255, longest)
    spec = TableSpec(name=table, columns=plan.columns)
    return compose_create_table(dialect, spec), plan.header


def insert_csv_rows(
    conn,
    name: str,
    csv_text: str,
    *,
    plan: CsvPlan | None = None,
    cancel: CancelToken | None = None,
) -> int:
    """Insert the CSV's rows into the just-created table ``name``; return the count.

    Rows go in batches on ``conn`` (the import's transaction). A cancellation
    between batches raises :class:`~dbvisual.core.rowstream.Cancelled`, which
    the caller turns into a rollback. ``plan`` is the analysis made when the
    file was chosen; without it the text is analysed again.
    """
    plan = plan or analyze_csv(csv_text, cancel)
    table = Table(name, MetaData(), *(Column(h) for h in plan.header))
    integer = [column.type == "integer" for column in plan.columns]
    batch: list[dict[str, Any]] = []
    inserted = 0

    def flush() -> None:
        nonlocal inserted
        if cancel:
            cancel.check()
        if batch:
            conn.execute(table.insert(), batch)
            inserted += len(batch)
            batch.clear()

    for line, row in _csv_records(csv_text):
        if line == 1:
            continue  # header
        batch.append(
            {
                column: (int(value) if value else None) if integer[i] else value
                for i, (column, value) in enumerate(zip(plan.header, row, strict=True))
            }
        )
        if len(batch) >= _IMPORT_BATCH:
            flush()
    flush()
    return inserted


def export_table_csv(
    engine: Engine,
    table: Table,
    target: Path,
    *,
    for_spreadsheet: bool = False,
    cancel: CancelToken | None = None,
) -> int:
    """Write every row of ``table`` to the CSV file ``target``; return the count.

    Rows are fetched and written a batch at a time, so memory stays flat
    however large the table is. By default values are written as stored (UTF-8,
    re-importable); ``for_spreadsheet=True`` escapes formula-like text and adds
    a byte-order mark so Excel reads the file as UTF-8. A cancelled export
    removes the partial file.
    """
    count = 0
    encoding = "utf-8-sig" if for_spreadsheet else "utf-8"
    try:
        with (
            engine.connect() as conn,
            target.open("w", encoding=encoding, newline="") as stream,
        ):
            writer = csv.writer(stream)
            wrote_header = False
            for fields, rows in iter_batches(
                conn, select(table), batch=_EXPORT_BATCH, cancel=cancel
            ):
                if not wrote_header:
                    writer.writerow(fields)
                    wrote_header = True
                if for_spreadsheet:
                    writer.writerows(
                        [neutralize_formula(value) for value in row] for row in rows
                    )
                else:
                    writer.writerows(rows)
                count += len(rows)
            if not wrote_header:  # an empty table still gets its header line
                writer.writerow([column.name for column in table.columns])
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return count


def table_to_csv(engine: Engine, table: Table, *, for_spreadsheet: bool = False) -> str:
    """Render every row of ``table`` to CSV text (for small tables and tests).

    The Database page exports through :func:`export_table_csv`, which writes to
    a file instead of building the text in memory.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    with engine.connect() as conn:
        writer.writerow([column.name for column in table.columns])
        for _fields, rows in iter_batches(conn, select(table), batch=_EXPORT_BATCH):
            if for_spreadsheet:
                writer.writerows(
                    [neutralize_formula(value) for value in row] for row in rows
                )
            else:
                writer.writerows(rows)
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
