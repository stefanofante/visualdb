"""Helpers of the Database page: CSV import/export and AI-proposed DDL.

UI-agnostic and testable.

CSV import
    A CSV carries no types, so each column gets the most specific type that
    *every* non-empty value of it can be read as under the file's format (see
    :mod:`dbvisual.app.csv_format`): whole number, decimal number, date, date
    and time, time, otherwise text. Codes with leading zeros stay text, and the
    user can keep any column as text. Decimal columns keep the digits written
    in the file (``12,50`` is stored and read back as 12.50).

    The importer can mark one column as primary key; without a key the new
    table can be browsed but its rows cannot be edited or paged, because
    nothing identifies a single row. A column is offered as key only when its
    values are present and distinct *as they will be written*: ``1`` and `` 1``
    are both the integer 1, so such a column is not a key. Analysis and load
    convert values with the same functions, so they cannot disagree.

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

from dbvisual.i18n import t as tr

import csv
import io
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import sqlglot
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Engine,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Time,
    select,
)
from sqlglot import exp
from sqlglot.errors import SqlglotError

from dbvisual.app.ai.provider import HttpClient, ddl_system_prompt, get_provider
from dbvisual.app.csv_format import DEFAULT as DEFAULT_FORMAT
from dbvisual.app.csv_format import (
    CsvFormat,
    convert,
    converter,
    decimal_parts,
    format_value,
    parser,
)
from dbvisual.app.exports import neutralize_formula
from dbvisual.core.introspect import get_primary_key, list_tables
from dbvisual.core.rowstream import CancelToken, iter_batches
from dbvisual.core.schema_ddl import ColumnSpec, TableSpec, compose_create_table

# Rows fetched and written per round trip when exporting a table, and rows
# sent per INSERT batch when importing.
_EXPORT_BATCH = 5000
_IMPORT_BATCH = 5000

_SQLGLOT_DIALECT = {"postgresql": "postgres", "mssql": "tsql", "mariadb": "mysql"}


def rows_from_csv(
    text: str, fmt: CsvFormat = DEFAULT_FORMAT
) -> tuple[list[str], list[list[str]]]:
    """Parse CSV ``text`` into ``(header, rows)``.

    Raises ``ValueError`` for duplicate column names or a row whose length
    differs from the header. An empty header cell is named ``col<N>``.
    """
    data = [row for _number, row in _csv_records(text, fmt)]
    if not data:
        return [], []
    header = _header(data[0])
    for line, row in enumerate(data[1:], 2):
        if len(row) != len(header):
            raise ValueError(
                tr(
                    "schema_service.csv_row_line_has_len_row_fields_4566b8",
                    line=line,
                    len_row=len(row),
                    len_header=len(header),
                )
            )
    return header, data[1:]


def _header(first: list[str]) -> list[str]:
    header = [name.strip() or f"col{i + 1}" for i, name in enumerate(first)]
    if not header or len(set(header)) != len(header):
        raise ValueError(tr("schema_service.csv_column_names_must_be_unique_e86224"))
    return header


def _lines(text: str) -> Iterator[str]:
    """Yield the lines of ``text`` with their line endings, one at a time.

    ``io.StringIO(text)`` would copy the whole text, and ``splitlines`` builds all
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


def _csv_records(
    text: str, fmt: CsvFormat = DEFAULT_FORMAT
) -> Iterator[tuple[int, list[str]]]:
    """Yield ``(record number, fields)`` for every CSV record, header included.

    Lines keep their terminators, so a quoted field may span several lines and
    may contain the delimiter.
    """
    yield from enumerate(csv.reader(_lines(text), delimiter=fmt.delimiter), 1)


@dataclass
class CsvPlan:
    """What the analysis of a CSV learned; the load follows it to the letter."""

    header: list[str]
    columns: list[ColumnSpec]
    row_count: int
    key_candidates: list[str]
    fmt: CsvFormat = DEFAULT_FORMAT
    # The first data rows as written, for the preview shown before the import.
    sample: list[list[str]] = field(default_factory=list)
    # Longest value of each column, in characters (a text key needs a length).
    longest: dict[str, int] = field(default_factory=dict)

    def preview(self) -> list[dict[str, Any]]:
        """Per column: name, proposed type and sample values, raw and as read."""
        lines = []
        for position, column in enumerate(self.columns):
            examples = []
            for row in self.sample:
                raw = row[position]
                examples.append((raw, convert(raw, column.type, self.fmt)))
            lines.append({"name": column.name, "type": column.type, "values": examples})
        return lines


_SAMPLE_ROWS = 5
# Types tried for a column, most specific first. Text always fits.
_TYPED = ("integer", "decimal", "date", "timestamp", "time")


def _analyze(
    records: Callable[[], Iterator[tuple[int, list[str]]]],
    fmt: CsvFormat,
    keep_text: frozenset[str],
    cancel: CancelToken | None,
    dialect: str = "sqlite",
) -> CsvPlan:
    """Streaming passes over ``records()``: types, storage fidelity, then keys.

    Pass 1 narrows, column by column, the types every value can be read as.
    Pass 2 converts the values of the columns that may still be a key exactly
    as the load will, and keeps only those whose converted values are all
    distinct. Memory is bounded by the distinct values of those columns.
    """
    stream = records()
    first = next(stream, None)
    if first is None:
        raise ValueError(tr("schema_service.csv_is_empty_936641"))
    header = _header(first[1])
    width = len(header)
    possible: list[set[str]] = [
        set() if name in keep_text else set(_TYPED) for name in header
    ]
    parsers = {kind: parser(kind, fmt) for kind in _TYPED if kind != "decimal"}
    seen_value = [False] * width
    has_empty = [False] * width
    has_fraction = [False] * width
    digits = [0] * width  # longest integer part of a decimal column
    scale = [0] * width  # longest fraction of a decimal column
    longest = [0] * width  # longest text, for a text key on servers that need it
    sample: list[list[str]] = []
    row_count = 0
    for line, row in stream:
        if len(row) != width:
            raise ValueError(
                tr(
                    "schema_service.csv_row_line_has_len_row_fields_3e60e4",
                    line=line,
                    len_row=len(row),
                    width=width,
                )
            )
        row_count += 1
        if len(sample) < _SAMPLE_ROWS:
            sample.append(list(row))
        if cancel and row_count % _IMPORT_BATCH == 0:
            cancel.check()
        for i, value in enumerate(row):
            if value == "":
                has_empty[i] = True
                continue
            seen_value[i] = True
            if len(value) > longest[i]:
                longest[i] = len(value)
            kinds = possible[i]
            if not kinds:
                continue
            for kind in tuple(kinds):
                if kind == "decimal":
                    parts = decimal_parts(value, fmt)
                    if parts is None:
                        kinds.discard(kind)
                        continue
                    whole, fraction = parts
                    if fraction or "e" in value.lower():
                        has_fraction[i] = True
                        if len(fraction) > scale[i]:
                            scale[i] = len(fraction)
                    size = len(whole.lstrip("-").lstrip("0"))
                    if size > digits[i]:
                        digits[i] = size
                elif parsers[kind](value) is None:
                    kinds.discard(kind)

    columns: list[ColumnSpec] = []
    for i, name in enumerate(header):
        kinds = possible[i] if seen_value[i] else set()
        if "integer" in kinds:
            column = ColumnSpec(name=name, type="integer")
        elif "decimal" in kinds and has_fraction[i]:
            # Enough digits for every value of the file, and the scale written
            # in it, so 12,50 is stored and read back with both decimals.
            column = ColumnSpec(
                name=name,
                type="decimal",
                length=max(1, digits[i] + scale[i]),
                scale=scale[i],
            )
        elif "date" in kinds:
            column = ColumnSpec(name=name, type="date")
        elif "timestamp" in kinds:
            column = ColumnSpec(name=name, type="timestamp")
        elif "time" in kinds:
            column = ColumnSpec(name=name, type="time")
        else:
            column = ColumnSpec(name=name, type="text")
        columns.append(column)

    # Decide the destination type before comparing keys. SQLite's NUMERIC binds
    # through float and SQLAlchemy formats its readback at the declared scale.
    # Test that very same round trip; a lossy column keeps its original text.
    decimals = {i: c for i, c in enumerate(columns) if c.type == "decimal"}
    for i, column in tuple(decimals.items()):
        if column.length > 38:
            columns[i] = ColumnSpec(name=column.name, type="text")
            del decimals[i]
    if dialect == "sqlite" and decimals:
        from sqlalchemy.dialects.sqlite import dialect as sqlite_dialect

        target = sqlite_dialect()
        processors = {
            i: Numeric(c.length, c.scale).result_processor(target, None)
            for i, c in decimals.items()
        }
        for number, (_line, row) in enumerate(records()):
            if not number:
                continue
            if cancel and number % _IMPORT_BATCH == 0:
                cancel.check()
            for i in tuple(decimals):
                if row[i] == "":
                    continue
                value = convert(row[i], "decimal", fmt)
                if processors[i](float(value)) != value:
                    columns[i] = ColumnSpec(name=columns[i].name, type="text")
                    del decimals[i]
            if not decimals:
                break

    # Pass 2: a key is judged on the values that will be written.
    distinct: dict[int, set[Any]] = {
        i: set() for i in range(width) if row_count and not has_empty[i]
    }
    if distinct:
        converters = {i: parser(columns[i].type, fmt) for i in distinct}
        for number, (_line, row) in enumerate(records()):
            if number == 0:
                continue  # header
            if cancel and number % _IMPORT_BATCH == 0:
                cancel.check()
            for i in tuple(distinct):
                value = converters[i](row[i])
                values = distinct[i]
                if value in values:
                    del distinct[i]
                else:
                    values.add(value)
            if not distinct:
                break
    candidates = [name for i, name in enumerate(header) if i in distinct]
    return CsvPlan(
        header,
        columns,
        row_count,
        candidates,
        fmt,
        sample,
        dict(zip(header, longest, strict=True)),
    )


def analyze_csv(
    text: str,
    cancel: CancelToken | None = None,
    fmt: CsvFormat = DEFAULT_FORMAT,
    keep_text: frozenset[str] | set[str] | tuple[str, ...] = (),
    dialect: str = "sqlite",
) -> CsvPlan:
    """Read a CSV and return its columns, their types and its key candidates.

    ``fmt`` says how the file writes numbers, dates and times and which
    character separates its fields. ``keep_text`` names columns to store as
    text whatever they look like. Raises ``ValueError`` for an empty file,
    duplicate column names or a row of the wrong length (with its number).
    """
    return _analyze(
        lambda: _csv_records(text, fmt), fmt, frozenset(keep_text), cancel, dialect
    )


def _analyze_rows(header: list[str], rows: list[list[str]], fmt: CsvFormat) -> CsvPlan:
    return _analyze(lambda: enumerate([header, *rows], 1), fmt, frozenset(), None)


def infer_columns(
    header: list[str], rows: list[list[str]], fmt: CsvFormat = DEFAULT_FORMAT
) -> list[ColumnSpec]:
    """Infer column specs from a CSV header and its rows (see :func:`analyze_csv`)."""
    named = [name or f"col{i + 1}" for i, name in enumerate(header)]
    return _analyze_rows(named, rows, fmt).columns


def primary_key_candidates(
    header: list[str], rows: list[list[str]], fmt: CsvFormat = DEFAULT_FORMAT
) -> list[str]:
    """Columns whose values, as they will be written, are present and distinct."""
    if not rows:
        return []
    return _analyze_rows(header, rows, fmt).key_candidates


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
    again (and to use its format and its columns kept as text).
    """
    plan = plan or analyze_csv(text, dialect=dialect.name)
    columns = [replace(column) for column in plan.columns]  # the plan is not modified
    if primary_key is not None:
        if primary_key not in plan.key_candidates:
            raise ValueError(
                tr(
                    "schema_service.column_primary_key_r_cannot_be_the_292451",
                    primary_key=primary_key,
                )
            )
        column = columns[plan.header.index(primary_key)]
        column.primary_key = True
        column.nullable = False
        if column.type == "text":
            # MySQL and SQL Server cannot index an unbounded text column.
            column.length = max(255, plan.longest.get(primary_key, 0))
    spec = TableSpec(name=table, columns=columns)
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
    file was chosen; without it the text is analysed again with the default
    format. Values are converted by the functions the analysis used; a value
    that cannot be read is reported with its row and column.
    """
    plan = plan or analyze_csv(csv_text, cancel, dialect=conn.dialect.name)
    fmt = plan.fmt
    table = Table(
        name,
        MetaData(),
        *(
            Column(
                h,
                _load_type(c, conn.dialect.name),
                quote=True if conn.dialect.name == "duckdb" else None,
            )
            for h, c in zip(plan.header, plan.columns, strict=True)
        ),
    )
    converters = [converter(column.type, fmt) for column in plan.columns]
    header, width = plan.header, len(plan.header)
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

    for line, row in _csv_records(csv_text, fmt):
        if line == 1:
            continue  # header
        if len(row) != width:
            raise ValueError(
                tr(
                    "schema_service.csv_row_line_has_len_row_fields_3e60e4",
                    line=line,
                    len_row=len(row),
                    width=width,
                )
            )
        try:
            batch.append(
                {
                    name: to_value(value)
                    for name, to_value, value in zip(header, converters, row)
                }
            )
        except ValueError:
            # Find the column to name it; the fast path above does not track it.
            for name, to_value, value in zip(header, converters, row):
                try:
                    to_value(value)
                except ValueError as exc:
                    raise ValueError(
                        tr(
                            "schema_service.csv_row_line_column_name_r_exc_ffaa38",
                            line=line,
                            name=name,
                            exc=exc,
                        )
                    ) from exc
            raise
        if len(batch) >= _IMPORT_BATCH:
            flush()
    flush()
    return inserted


def _load_type(column: ColumnSpec, dialect: str = "sqlite") -> Any:
    """The SQLAlchemy type used to bind a column's values while loading."""
    if column.type == "decimal":
        if dialect == "duckdb":
            from dbvisual.core.duckdb_catalog import DuckDecimal

            return DuckDecimal(column.length, column.scale)
        return Numeric(column.length, column.scale)
    return {
        "integer": Integer(),
        "date": Date(),
        "timestamp": DateTime(),
        "time": Time(),
    }.get(column.type, String())


def export_table_csv(
    engine: Engine,
    table: Table,
    target: Path,
    *,
    for_spreadsheet: bool = False,
    cancel: CancelToken | None = None,
    fmt: CsvFormat = DEFAULT_FORMAT,
) -> int:
    """Write every row of ``table`` to the CSV file ``target``; return the count.

    Rows are fetched and written a batch at a time, so memory stays flat
    however large the table is. By default values are written as stored (UTF-8,
    re-importable); ``for_spreadsheet=True`` escapes formula-like text and adds
    a byte-order mark so Excel reads the file as UTF-8. ``fmt`` chooses the
    delimiter and how numbers, dates and times are written; the default is the
    application's own form. A cancelled export removes the partial file.
    """
    count = 0
    encoding = "utf-8-sig" if for_spreadsheet else "utf-8"
    try:
        with (
            engine.connect() as conn,
            target.open("w", encoding=encoding, newline="") as stream,
        ):
            writer = csv.writer(stream, delimiter=fmt.delimiter)
            wrote_header = False
            for fields, rows in iter_batches(
                conn, select(table), batch=_EXPORT_BATCH, cancel=cancel
            ):
                if not wrote_header:
                    writer.writerow(fields)
                    wrote_header = True
                writer.writerows(_written(rows, fmt, for_spreadsheet))
                count += len(rows)
            if not wrote_header:  # an empty table still gets its header line
                writer.writerow([column.name for column in table.columns])
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return count


def _written(rows: Any, fmt: CsvFormat, for_spreadsheet: bool) -> Any:
    """The rows as they go into the file: formatted, and escaped if asked."""
    if fmt != DEFAULT_FORMAT:
        rows = [[format_value(value, fmt) for value in row] for row in rows]
    if for_spreadsheet:
        rows = [[neutralize_formula(value) for value in row] for row in rows]
    return rows


def table_to_csv(
    engine: Engine,
    table: Table,
    *,
    for_spreadsheet: bool = False,
    fmt: CsvFormat = DEFAULT_FORMAT,
) -> str:
    """Render every row of ``table`` to CSV text (for small tables and tests).

    The Database page exports through :func:`export_table_csv`, which writes to
    a file instead of building the text in memory.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=fmt.delimiter)
    with engine.connect() as conn:
        writer.writerow([column.name for column in table.columns])
        for _fields, rows in iter_batches(conn, select(table), batch=_EXPORT_BATCH):
            writer.writerows(_written(rows, fmt, for_spreadsheet))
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
        raise ValueError(
            tr("schema_service.the_assistant_s_answer_is_not_valid_0312c7")
        ) from exc
    tree = trees[0] if len(trees) == 1 else None
    if (
        not isinstance(tree, exp.Create)
        or (tree.args.get("kind") or "").upper() != "TABLE"
        or tree.find(exp.Select, exp.Insert, exp.Delete, exp.Update, exp.Drop)
    ):
        raise ValueError(
            tr("schema_service.the_assistant_did_not_return_a_single_666bd2")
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
