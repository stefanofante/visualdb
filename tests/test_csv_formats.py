"""CSV import and export: key candidates on stored values, and file formats.

Review of 427e9ed, points 3 and 4. Every case loads into a real SQLite database
and reads the values back through the reflected table, as a sheet would.
"""

from __future__ import annotations

import csv
import io
import sqlite3
from datetime import date, datetime, time
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select

from dbvisual.app.csv_format import (
    DEFAULT,
    CsvFormat,
    format_value,
    parse_date,
    parse_decimal,
    parse_integer,
    parse_time,
    parse_timestamp,
    suggest_format,
)
from dbvisual.app.schema_service import (
    analyze_csv,
    csv_create_table_ddl,
    export_table_csv,
    insert_csv_rows,
    primary_key_candidates,
    rows_from_csv,
    table_to_csv,
)
from dbvisual.core.introspect import reflect_schema
from dbvisual.core.schema_ddl import DDLFollowUpError, execute_ddl

ITALIAN = CsvFormat(delimiter=";", decimal=",", date="dmy", time="24")
US = CsvFormat(delimiter=",", decimal=".", date="mdy", time="12")


@pytest.fixture
def database(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'csv.db'}")
    yield engine
    engine.dispose()


def _import(engine, name: str, text: str, key: str | None = None, **options):
    """Analyse, create and load, as the Import CSV dialog does."""
    plan = analyze_csv(text, dialect=engine.dialect.name, **options)
    sql, _header = csv_create_table_ddl(
        engine.dialect, name, text, primary_key=key, plan=plan
    )
    execute_ddl(
        engine, sql, after_ddl=lambda conn: insert_csv_rows(conn, name, text, plan=plan)
    )
    return plan


def _rows(engine, name: str) -> list[dict]:
    table = reflect_schema(engine).tables[name]
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(select(table)).mappings()]


def _types(plan) -> dict[str, str]:
    return {column.name: column.type for column in plan.columns}


# -- point 3: the proposed primary key ------------------------------------------------

SPACED = "id,contact_name\n1,A\n 1,B\n"


def test_a_key_is_proposed_only_if_the_stored_values_are_distinct(database) -> None:
    """``1`` and `` 1`` are the same integer: ``id`` cannot be the key."""
    plan = analyze_csv(SPACED)
    assert _types(plan) == {"id": "integer", "contact_name": "text"}
    assert plan.key_candidates == ["contact_name"]  # before the fix: ["id", "contact_name"]
    header, rows = rows_from_csv(SPACED)
    assert primary_key_candidates(header, rows) == ["contact_name"]

    with pytest.raises(ValueError, match="empty or repeated"):
        csv_create_table_ddl(database.dialect, "people", SPACED, primary_key="id")
    # Without a key both rows are loaded, each with the integer 1.
    _import(database, "people", SPACED)
    assert _rows(database, "people") == [{"id": 1, "contact_name": "A"}, {"id": 1, "contact_name": "B"}]
    # With the key that is offered the table gets it.
    _import(database, "people_by_name", SPACED, key="contact_name")
    raw = sqlite3.connect(database.url.database)
    try:
        assert [row[5] for row in raw.execute("pragma table_info(people_by_name)")] == [
            0,
            1,
        ]
    finally:
        raw.close()


def test_the_old_behaviour_would_have_failed_the_load(database) -> None:
    """What the review found: declaring ``id`` as key makes the load fail."""
    plan = analyze_csv(SPACED)
    plan.key_candidates = ["id", "contact_name"]  # what the analysis used to answer
    sql, _ = csv_create_table_ddl(
        database.dialect, "broken", SPACED, primary_key="id", plan=plan
    )
    with pytest.raises(DDLFollowUpError, match="UNIQUE constraint failed"):
        execute_ddl(
            database,
            sql,
            after_ddl=lambda conn: insert_csv_rows(conn, "broken", SPACED, plan=plan),
        )


def test_codes_with_leading_zeros_stay_text_and_can_be_the_key(database) -> None:
    text = "code,zip,qty\n001,00100,3\n1,20121,7\n01,00184,\n"
    plan = analyze_csv(text)
    assert _types(plan) == {"code": "text", "zip": "text", "qty": "integer"}
    # As text ``001``, ``1`` and ``01`` are three different codes.
    assert plan.key_candidates == ["code", "zip"]  # qty has an empty value
    _import(database, "codes", text, key="code")
    assert [(r["code"], r["zip"], r["qty"]) for r in _rows(database, "codes")] == [
        ("001", "00100", 3),
        ("1", "20121", 7),
        ("01", "00184", None),
    ]
    # A decimal key: 1.0 and 1.00 are the same number, so not a key.
    plan = analyze_csv("n,m\n1.0,1.5\n1.00,2.5\n")
    assert _types(plan) == {"n": "decimal", "m": "decimal"}
    assert plan.key_candidates == ["m"]
    # Dates in two spellings of the same day are not distinct either.
    plan = analyze_csv("d;x\n3/4/2026;a\n03/04/2026;b\n", fmt=ITALIAN)
    assert _types(plan)["d"] == "date" and plan.key_candidates == ["x"]


# -- CSV formatting and type inference ---------------------------------

ITALIAN_FILE = (
    "item_code;description;price;order_day;order_time;recorded_at;quantity;discount\n"
    '00123;"Screw; flat head";12,50;03/04/2026;13:30;03/04/2026 13:30:05;3;\n'
    "00124;Nut;0,05;31/12/2026;08:05:09;31/12/2026 08:05:09;10;-2,5\n"
    '00125;"Washer ""large""";1234,5;01/02/2026;23:59;01/02/2026 00:00;-4;10\n'
)


def test_an_italian_file_is_read_with_its_own_conventions(database) -> None:
    plan = _import(database, "stock_items", ITALIAN_FILE, key="item_code", fmt=ITALIAN)

    assert _types(plan) == {
        "item_code": "text",  # 00123 stays a code
        "description": "text",
        "price": "decimal",
        "order_day": "date",
        "order_time": "time",
        "recorded_at": "timestamp",
        "quantity": "integer",
        "discount": "decimal",
    }
    assert plan.key_candidates == ["item_code", "description", "price", "order_day", "order_time",
                                   "recorded_at", "quantity"]  # fmt: skip
    first, second, third = _rows(database, "stock_items")
    assert first == {
        "item_code": "00123",
        "description": "Screw; flat head",  # the delimiter inside quotes
        "price": Decimal("12.50"),  # both decimals, as written
        "order_day": date(2026, 4, 3),  # day first: 3 April
        "order_time": time(13, 30),
        "recorded_at": datetime(2026, 4, 3, 13, 30, 5),
        "quantity": 3,
        "discount": None,  # empty is empty, not zero
    }
    assert str(first["price"]) == "12.50" and str(second["price"]) == "0.05"
    assert (
        third["price"] == Decimal("1234.50")
        and third["description"] == 'Washer "large"'
    )
    assert second["discount"] == Decimal("-2.5") and third["discount"] == Decimal("10.0")
    assert second["order_day"] == date(2026, 12, 31) and third["quantity"] == -4
    # The column type declares the digits of the file.
    raw = sqlite3.connect(database.url.database)
    try:
        declared = {
            row[1]: row[2] for row in raw.execute("pragma table_info(stock_items)")
        }
    finally:
        raw.close()
    assert declared["price"] == "NUMERIC(6, 2)" and declared["item_code"].startswith(
        "VARCHAR"
    )


def test_an_ambiguous_date_follows_the_chosen_format() -> None:
    text = "when\n03/04/2026\n"
    as_day_first = analyze_csv(text, fmt=CsvFormat(date="dmy"))
    as_month_first = analyze_csv(text, fmt=CsvFormat(date="mdy"))
    assert as_day_first.preview()[0]["values"] == [("03/04/2026", date(2026, 4, 3))]
    assert as_month_first.preview()[0]["values"] == [("03/04/2026", date(2026, 3, 4))]
    # In the application's own format it is not a date at all: it stays text.
    assert _types(analyze_csv(text)) == {"when": "text"}
    # A value that only fits one order decides nothing by itself: the chosen
    # order is applied to the whole column, or the column is text.
    mixed = "when\n03/04/2026\n25/12/2026\n"
    assert _types(analyze_csv(mixed, fmt=CsvFormat(date="dmy"))) == {"when": "date"}
    assert _types(analyze_csv(mixed, fmt=CsvFormat(date="mdy"))) == {"when": "text"}
    assert parse_date("31/02/2026", ITALIAN) is None  # not a day of the calendar


def test_a_us_file_with_quoted_thousands_and_12_hour_times(database) -> None:
    text = 'amount,day,at\n"1,234.50",04/05/2026,1:30 PM\n99.5,12/31/2026,12:05 AM\n'
    plan = _import(database, "us", text, fmt=US)
    # A thousands separator is not accepted in a number: the column stays text
    # and nothing is guessed. The date and the time are read as chosen.
    assert _types(plan) == {"amount": "text", "day": "date", "at": "time"}
    first, second = _rows(database, "us")
    assert first == {"amount": "1,234.50", "day": date(2026, 4, 5), "at": time(13, 30)}
    assert second["at"] == time(0, 5) and second["day"] == date(2026, 12, 31)
    assert (
        parse_time("12:00 PM", US) == time(12, 0) and parse_time("13:00 PM", US) is None
    )
    assert parse_time("1:30 pm", US) == time(13, 30) and parse_time("1:30", US) is None


def test_the_default_format_reads_the_files_it_always_read(database) -> None:
    """Integers and text, comma-delimited: unchanged by the new options."""
    text = "id,name,zip,note\n1,Ann,00100,\n2,Bob,20121,x\n"
    plan = _import(database, "plain", text, key="id")
    assert plan.fmt == DEFAULT
    assert _types(plan) == {
        "id": "integer",
        "name": "text",
        "zip": "text",
        "note": "text",
    }
    assert plan.key_candidates == ["id", "name", "zip"]
    assert _rows(database, "plain") == [
        {"id": 1, "name": "Ann", "zip": "00100", "note": None},
        {"id": 2, "name": "Bob", "zip": "20121", "note": "x"},
    ]
    assert table_to_csv(database, reflect_schema(database).tables["plain"]) == (
        "id,name,zip,note\r\n1,Ann,00100,\r\n2,Bob,20121,x\r\n"
    )
    # Numbers too large for an integer column stay text, as before.
    assert _types(analyze_csv("n\n12345678901\n")) == {"n": "text"}
    # ISO dates and point decimals need no option.
    typed = analyze_csv("d,t,p\n2026-12-31,2026-12-31T08:00:00,12.50\n")
    assert _types(typed) == {"d": "date", "t": "timestamp", "p": "decimal"}


def test_a_column_can_be_kept_as_text(database) -> None:
    text = "ref;price\n10;12,50\n20;7,00\n"
    plan = _import(database, "kept", text, fmt=ITALIAN, keep_text={"ref", "price"})
    assert _types(plan) == {"ref": "text", "price": "text"}
    assert _rows(database, "kept") == [
        {"ref": "10", "price": "12,50"},
        {"ref": "20", "price": "7,00"},
    ]


def test_the_preview_shows_what_was_written_and_what_will_be_stored() -> None:
    plan = analyze_csv(ITALIAN_FILE, fmt=ITALIAN)
    by_name = {line["name"]: line for line in plan.preview()}
    assert by_name["price"]["type"] == "decimal"
    assert by_name["price"]["values"][0] == ("12,50", Decimal("12.50"))
    assert by_name["item_code"]["values"][0] == ("00123", "00123")
    assert by_name["discount"]["values"][0] == ("", None)
    assert by_name["order_time"]["values"][1] == ("08:05:09", time(8, 5, 9))
    # Read with the wrong delimiter the file does not hold together, and the
    # message says where; the delimiter proposed for it is the right one.
    with pytest.raises(ValueError, match="CSV row 2 has 2 fields; expected 1"):
        analyze_csv(ITALIAN_FILE)
    assert suggest_format(ITALIAN_FILE) == CsvFormat(delimiter=";", decimal=",")
    assert suggest_format("a,b\n1,2\n") == DEFAULT
    assert suggest_format('"a;b",c\n') == DEFAULT  # a delimiter inside quotes
    assert suggest_format("a\tb\n").delimiter == "\t"


def test_a_malformed_row_is_reported_with_its_number() -> None:
    with pytest.raises(ValueError, match="CSV row 3 has 2 fields; expected 3"):
        analyze_csv("a;b;c\n1;2;3\n4;5\n", fmt=ITALIAN)
    with pytest.raises(ValueError, match="cannot both be a comma"):
        CsvFormat(delimiter=",", decimal=",")
    # A plan made with one format is not usable to load other text: the value
    # that does not fit is named with its row and column.
    plan = analyze_csv("n;d\n1;03/04/2026\n", fmt=ITALIAN)
    engine = create_engine("sqlite://")
    sql, _ = csv_create_table_ddl(engine.dialect, "t", "", plan=plan)
    with pytest.raises(DDLFollowUpError, match="CSV row 2, column 'd'"):
        execute_ddl(
            engine,
            sql,
            after_ddl=lambda conn: insert_csv_rows(
                conn, "t", "n;d\n1;2026-04-03\n", plan=plan
            ),
        )


def test_export_and_import_again_in_the_same_format(database, tmp_path) -> None:
    _import(database, "stock_items", ITALIAN_FILE, key="item_code", fmt=ITALIAN)
    table = reflect_schema(database).tables["stock_items"]

    target = tmp_path / "stock_items.csv"
    assert export_table_csv(database, table, target, fmt=ITALIAN) == 3
    written = target.read_text(encoding="utf-8")
    lines = list(csv.reader(io.StringIO(written), delimiter=";"))
    assert lines[0] == ["item_code", "description", "price", "order_day", "order_time", "recorded_at",
                        "quantity", "discount"]  # fmt: skip
    assert lines[1] == ["00123", "Screw; flat head", "12,50", "03/04/2026", "13:30:00",
                        "03/04/2026 13:30:05", "3", ""]  # fmt: skip
    assert lines[3][2] == "1234,50" and lines[2][7] == "-2,5"
    assert '"Screw; flat head"' in written  # quoted, because it holds the delimiter

    # The exported file, imported with the same options, gives the same table.
    _import(database, "reimported", written, key="item_code", fmt=ITALIAN)
    assert _rows(database, "reimported") == _rows(database, "stock_items")

    # Exported in the application's own form it needs no option to come back.
    plain = table_to_csv(database, table)
    assert plain.splitlines()[1] == (
        "00123,Screw; flat head,12.50,2026-04-03,13:30:00,2026-04-03 13:30:05,3,"
    )
    _import(database, "default_format", plain, key="item_code")
    assert _rows(database, "default_format") == _rows(database, "stock_items")

    # For a spreadsheet: the same format, and text that looks like a formula escaped.
    with database.begin() as conn:
        conn.execute(
            table.update().where(table.c.item_code == "00124").values(description="=1+1")
        )
    safe = tmp_path / "sheet.csv"
    export_table_csv(database, table, safe, for_spreadsheet=True, fmt=ITALIAN)
    text = safe.read_text(encoding="utf-8-sig")
    assert "'=1+1" in text and "-2,5" in text  # a negative number is not escaped


# -- the value functions ---------------------------------------------------------------------


def test_numbers_are_read_only_when_they_would_come_back_as_written() -> None:
    assert parse_integer("42") == 42 and parse_integer(" 42 ") == 42
    for text in ("007", "+5", "1.0", "1e3", "", "2147483648", "--1", "1 000"):
        assert parse_integer(text) is None, text
    assert parse_decimal("12,50", ITALIAN) == Decimal("12.50")
    assert str(parse_decimal("12,50", ITALIAN)) == "12.50"
    assert parse_decimal("-0,5", ITALIAN) == Decimal("-0.5")
    assert parse_decimal("7", ITALIAN) == Decimal("7")
    for text in ("1.234,50", "12.50", "012,5", ",5", "5,", "1,2,3", "abc"):
        assert parse_decimal(text, ITALIAN) is None, text
    assert parse_decimal("1,5e3", ITALIAN) == Decimal("1500")
    assert parse_decimal("12.50", DEFAULT) == Decimal("12.50")
    assert parse_decimal("12,50", DEFAULT) is None
    assert parse_timestamp("2026-12-31 23:59:59.250", DEFAULT) == datetime(
        2026, 12, 31, 23, 59, 59, 250000
    )
    assert parse_timestamp("2026-12-31", DEFAULT) is None


def test_values_are_written_in_the_format_and_unchanged_by_default() -> None:
    values = [Decimal("12.50"), 1.5, date(2026, 4, 3), time(13, 30), None, "x", 7, True]
    assert [format_value(v, DEFAULT) for v in values] == values
    assert [format_value(v, ITALIAN) for v in values] == [
        "12,50", "1,5", "03/04/2026", "13:30:00", None, "x", 7, True,
    ]  # fmt: skip
    assert format_value(datetime(2026, 4, 3, 13, 30, 5), US) == "04/03/2026 1:30:05 PM"
    assert format_value(time(0, 5), US) == "12:05:00 AM"
    assert format_value(Decimal("1E+3"), ITALIAN) == "1000"
