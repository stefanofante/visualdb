"""CSV export for data exchange and for spreadsheets, CSV import with a
primary key, and the limits on what the DDL assistant may return.
"""

from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text

from dbvisual.app.exports import data_csv, neutralize_formula, spreadsheet_csv
from dbvisual.app.schema_service import (
    csv_create_table_ddl,
    ensure_create_table,
    insert_csv_rows,
    primary_key_candidates,
    rows_from_csv,
    schema_for_ddl_prompt,
    table_to_csv,
)
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.introspect import get_primary_key, reflect_schema
from dbvisual.core.schema_ddl import (
    execute_ddl,
)


@pytest.fixture
def db():
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=":memory:"))
    yield engine
    engine.dispose()


# -- M07: spreadsheet-safe CSV -----------------------------------------------

_RISKY = ["=1+1", "+39 06 1234", "-cmd|' /C calc'!A0", "@SUM(A1)", "\t=1", "\r=1"]


def test_spreadsheet_csv_neutralizes_formula_text_only() -> None:
    for value in _RISKY:
        assert neutralize_formula(value) == "'" + value
    # Typed values and ordinary text are written unchanged.
    for value in (-5, Decimal("-1.50"), date(2026, 1, 2), None, True, "a=b", "x-1"):
        assert neutralize_formula(value) is value

    rows = [{"name": "=HYPERLINK(1)", "amount": -5, "note": "plain"}]
    parsed = list(
        csv.reader(
            io.StringIO(
                spreadsheet_csv(
                    ["Name", "Amount", "=H"], ["name", "amount", "note"], rows
                )
            )
        )
    )
    assert parsed == [["Name", "Amount", "'=H"], ["'=HYPERLINK(1)", "-5", "plain"]]


def test_table_export_is_exact_by_default_and_safe_on_request(db) -> None:
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE t (id INTEGER PRIMARY KEY, note TEXT)"))
        conn.execute(text("INSERT INTO t VALUES (1, '=1+1'), (2, 'ok'), (3, NULL)"))
    table = reflect_schema(db).tables["t"]

    exact = list(csv.reader(io.StringIO(table_to_csv(db, table))))
    assert exact == [["id", "note"], ["1", "=1+1"], ["2", "ok"], ["3", ""]]
    # The exact export round-trips through the importer.
    assert rows_from_csv(table_to_csv(db, table))[1][0] == ["1", "=1+1"]

    safe = list(csv.reader(io.StringIO(table_to_csv(db, table, for_spreadsheet=True))))
    assert safe[1] == ["1", "'=1+1"] and safe[2] == ["2", "ok"]
    assert data_csv(["a"], [["=x"]]).splitlines() == ["a", "=x"]


# -- M13: a CSV import can get a primary key ---------------------------------

_CSV = "code,name,qty\n001,Pen,3\n002,Book,7\n003,Pen,\n"


def test_primary_key_candidates_need_distinct_non_empty_values() -> None:
    header, rows = rows_from_csv(_CSV)
    assert primary_key_candidates(header, rows) == ["code"]
    assert primary_key_candidates(["a"], []) == []


def test_csv_import_with_key_makes_the_table_editable(db) -> None:
    sql, _ = csv_create_table_ddl(db.dialect, "items", _CSV, primary_key="code")
    execute_ddl(db, sql, after_ddl=lambda conn: insert_csv_rows(conn, "items", _CSV))
    metadata = reflect_schema(db)
    assert get_primary_key(metadata, "items") == ["code"]
    with db.connect() as conn:
        # Leading zeros survive: the key column stayed text.
        assert conn.execute(
            text("SELECT code FROM items ORDER BY code")
        ).scalars().all() == [
            "001",
            "002",
            "003",
        ]
    with pytest.raises(ValueError, match="empty or repeated"):
        csv_create_table_ddl(db.dialect, "items2", _CSV, primary_key="name")
    with pytest.raises(ValueError, match="empty or repeated"):
        csv_create_table_ddl(db.dialect, "items2", _CSV, primary_key="qty")


# -- M16: the DDL assistant ---------------------------------------------------


def test_assistant_answer_must_be_one_create_table() -> None:
    ensure_create_table("CREATE TABLE t (id INTEGER PRIMARY KEY, name TEXT)", "sqlite")
    ensure_create_table(
        "CREATE TABLE child (id INT PRIMARY KEY, p INT REFERENCES parent(id))",
        "postgresql",
    )
    for answer in (
        "DROP TABLE customers",
        "CREATE TABLE t (id INT); DROP TABLE customers",
        "CREATE TABLE t AS SELECT * FROM customers",
        "ALTER TABLE customers ADD COLUMN x INT",
        "CREATE VIEW v AS SELECT 1",
        "Sure! Here is your table.",
        "",
    ):
        with pytest.raises(ValueError):
            ensure_create_table(answer, "sqlite")


def test_ddl_prompt_shares_table_names_and_keys_only(metadata) -> None:
    assert schema_for_ddl_prompt(metadata) == {"customers": ["id"], "orders": ["id"]}
