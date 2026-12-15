"""Destination storage, exact decimal binding, temporal fractions and numeric CSV."""

from datetime import datetime, time
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects import mysql

from dbvisual.app.csv_format import CsvFormat, format_value, parse_time
from dbvisual.app.schema_service import (
    analyze_csv,
    csv_create_table_ddl,
    insert_csv_rows,
    table_to_csv,
)
from dbvisual.core.introspect import reflect_schema
from dbvisual.core.schema_ddl import ColumnSpec, TableSpec, compose_create_table


@pytest.mark.parametrize("dialect", ["sqlite", "duckdb"])
@pytest.mark.parametrize("clock", ["12", "24"])
def test_actual_decimal_and_temporal_read_export_reimport(tmp_path, dialect, clock):
    engine = create_engine(f"{dialect}:///{tmp_path / ('values.' + dialect)}")
    fmt = CsvFormat(delimiter=";", decimal=",", time=clock)
    at = "1:30:05.123456 PM" if clock == "12" else "13:30:05.123456"
    text = (
        "id;amount;small;at;stamp;code\n"
        f"1;9007199254740993,01;1,25e-7;{at};2026-04-03 {at};00123\n"
        f"2;9007199254740993,02;2,5e-7;{at};2026-04-03 {at};00124\n"
    )

    def load(name, text):
        plan = analyze_csv(text, fmt=fmt, dialect=dialect)
        assert plan.key_candidates[:2] == ["id", "amount"]
        types = {c.name: c.type for c in plan.columns}
        assert types["amount"] == ("text" if dialect == "sqlite" else "decimal")
        sql, _ = csv_create_table_ddl(engine.dialect, name, text, plan=plan)
        with engine.begin() as conn:
            conn.exec_driver_sql(sql)
            insert_csv_rows(conn, name, text, plan=plan)
        table = reflect_schema(engine).tables[name]
        with engine.connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(select(table).order_by(table.c.id)).mappings()
            ]
        return rows, table

    try:
        first, table = load("first_values", text)
        assert first[0]["amount"] == (
            "9007199254740993,01"
            if dialect == "sqlite"
            else Decimal("9007199254740993.01")
        )
        assert first[1]["amount"] == (
            "9007199254740993,02"
            if dialect == "sqlite"
            else Decimal("9007199254740993.02")
        )
        assert first[0]["small"] == Decimal("0.000000125")
        assert first[0]["at"] == time(13, 30, 5, 123456)
        assert first[0]["stamp"] == datetime(2026, 4, 3, 13, 30, 5, 123456)
        exported = table_to_csv(engine, table, fmt=fmt)
        second, _ = load("second_values", exported)
        assert second == first
    finally:
        engine.dispose()


def test_sqlite_precision_fallback_precedes_key_comparison():
    plan = analyze_csv("value\n1.00000000000000001\n1.00000000000000002\n")
    assert plan.columns[0].type == "text"
    assert plan.key_candidates == ["value"]
    assert plan.preview()[0]["values"][0] == (
        "1.00000000000000001",
        "1.00000000000000001",
    )
    numeric = analyze_csv("id,name\n1,A\n 1,B\n")
    assert "id" not in numeric.key_candidates


def test_mysql_ordinary_text_and_bounded_key_compile():
    ddl = compose_create_table(
        mysql.dialect(),
        TableSpec(
            "records",
            [
                ColumnSpec("id", "text", length=255, primary_key=True),
                ColumnSpec("name", "text"),
            ],
        ),
    )
    assert "VARCHAR(255)" in ddl and "name TEXT" in ddl
    plan = analyze_csv("id,name\n1,A\n 1,B\n", dialect="mysql")
    sql, _ = csv_create_table_ddl(mysql.dialect(), "records", "", plan=plan)
    assert "name TEXT" in sql and "PRIMARY KEY" not in sql


@pytest.mark.parametrize("clock", ["12", "24"])
def test_fractional_seconds_in_both_time_formats(clock):
    fmt = CsvFormat(time=clock)
    assert parse_time(str(format_value(time(23, 59, 59, 123), fmt)), fmt) == time(
        23, 59, 59, 123
    )
