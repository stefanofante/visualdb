"""Bounded memory and cancellation on large tables (review finding M08).

Reports stop at a row limit and say so, master records are paged, a table is
exported batch by batch, and a CSV is analysed and loaded by streaming. Each of
the long operations can be cancelled; a cancelled import leaves no table.
"""

from __future__ import annotations

import csv
import sqlite3
import threading
import time
import tracemalloc

import pytest
from sqlalchemy import text

from dbvisual.app.editor_query import count_rows, fetch_page
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec, load_report, load_report_rows
from dbvisual.app.schema_service import (
    analyze_csv,
    csv_create_table_ddl,
    export_table_csv,
    infer_columns,
    insert_csv_rows,
    primary_key_candidates,
    rows_from_csv,
    table_to_csv,
)
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.introspect import reflect_schema
from dbvisual.core.rowstream import Cancelled, CancelToken, fetch_limited, iter_batches
from dbvisual.core.schema_ddl import DDLFollowUpError, execute_ddl

ROWS = 60_000


@pytest.fixture(scope="module")
def big(tmp_path_factory):
    path = tmp_path_factory.mktemp("big") / "big.db"
    con = sqlite3.connect(path)
    con.execute(
        "create table orders (id integer primary key, customer text, amount real)"
    )
    con.executemany(
        "insert into orders values (?,?,?)",
        ((i, f"Customer {i % 500} " + "x" * 40, i * 1.5) for i in range(1, ROWS + 1)),
    )
    con.commit()
    con.close()
    engine = build_engine(
        ConnectionConfig(dialect="sqlite", database=str(path), must_exist=True)
    )
    metadata = reflect_schema(engine)
    spec = build_queryspec(metadata, "orders", ["customer", "amount"], [])
    yield engine, metadata, spec
    engine.dispose()


def _peak_mb(work) -> float:
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1] / 1e6
    finally:
        tracemalloc.stop()


# -- reports ------------------------------------------------------------------


def test_report_stops_at_the_row_limit_and_says_so(big) -> None:
    engine, metadata, spec = big
    builder = ReportSpec(connection_id=1, spec=spec)
    custom = ReportSpec(
        connection_id=1,
        source="custom",
        custom_sql="select id, customer from orders where id > :low order by id",
        params=[{"name": "low", "type": "integer"}],
    )
    limited = load_report(engine, metadata, builder, limit=1000)
    assert (len(limited.rows), limited.truncated) == (1000, True)
    assert limited.fields == ["id", "customer", "amount"]

    exact = load_report(engine, metadata, custom, {"low": ROWS - 1000}, limit=1000)
    assert (len(exact.rows), exact.truncated) == (1000, False)  # exactly the limit
    assert exact.rows[0]["id"] == ROWS - 999

    everything = load_report(engine, metadata, builder, limit=None)
    assert (len(everything.rows), everything.truncated) == (ROWS, False)
    assert len(load_report_rows(engine, metadata, builder)[1]) == ROWS


def test_report_memory_follows_the_limit_not_the_table(big) -> None:
    engine, metadata, spec = big
    report = ReportSpec(connection_id=1, spec=spec)
    limited = _peak_mb(lambda: load_report(engine, metadata, report, limit=1000))
    unlimited = _peak_mb(lambda: load_report(engine, metadata, report, limit=None))
    # 60 times the rows cost many times the memory; the limited load stays small.
    assert limited < 5 and unlimited > 5 * limited


def test_report_load_can_be_cancelled_between_batches(big) -> None:
    engine, metadata, spec = big
    report = ReportSpec(connection_id=1, spec=spec)
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        load_report(engine, metadata, report, limit=None, cancel=token)

    token, seen = CancelToken(), 0
    with engine.connect() as conn, pytest.raises(Cancelled):
        for _fields, rows in iter_batches(
            conn, text("select * from orders"), batch=500, cancel=token
        ):
            seen += len(rows)
            token.cancel()  # pressed while the first batch is being handled
    assert seen == 500
    # The connection went back to the pool usable.
    with engine.connect() as conn:
        assert conn.execute(text("select count(*) from orders")).scalar() == ROWS


def test_a_statement_still_executing_is_interrupted(big) -> None:
    engine, _metadata, _spec = big
    # Counts for a very long time before returning its single row.
    endless = text(
        "with recursive n(i) as (select 1 union all select i + 1 from n "
        "where i < 2000000000) select count(*) from n"
    )
    token = CancelToken()
    outcome: list[str] = []

    def work() -> None:
        try:
            with engine.connect() as conn:
                fetch_limited(conn, endless, cancel=token)
            outcome.append("finished")
        except Cancelled:
            outcome.append("cancelled")

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(0.3)
    pressed = time.perf_counter()
    token.cancel()
    thread.join(10)
    assert outcome == ["cancelled"]
    assert time.perf_counter() - pressed < 5


# -- master-detail ------------------------------------------------------------


def test_masters_are_paged_and_counted(big) -> None:
    engine, metadata, spec = big
    assert count_rows(engine, metadata, spec, {}) == ROWS
    first = fetch_page(engine, metadata, spec, {}, 0, 200)
    assert [r["id"] for r in first.rows] == list(range(1, 201)) and first.has_next
    last = fetch_page(engine, metadata, spec, {}, (ROWS - 1) // 200, 200)
    assert last.rows[-1]["id"] == ROWS and not last.has_next
    assert _peak_mb(lambda: fetch_page(engine, metadata, spec, {}, 100, 200)) < 2


# -- export -------------------------------------------------------------------


def test_table_export_streams_to_a_file(big, tmp_path) -> None:
    engine, metadata, _spec = big
    table = metadata.tables["orders"]
    target = tmp_path / "orders.csv"
    peak = _peak_mb(lambda: export_table_csv(engine, table, target))
    assert peak < 10  # one batch at a time, not 60,000 rows of text
    with target.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["id", "customer", "amount"] and len(rows) == ROWS + 1
    assert rows[-1][0] == str(ROWS)

    safe = tmp_path / "safe.csv"
    assert export_table_csv(engine, table, safe, for_spreadsheet=True) == ROWS
    assert safe.read_bytes().startswith(b"\xef\xbb\xbf")  # BOM for Excel


def test_cancelled_export_leaves_no_partial_file(big, tmp_path) -> None:
    engine, metadata, _spec = big
    token = CancelToken()
    token.cancel()
    target = tmp_path / "partial.csv"
    with pytest.raises(Cancelled):
        export_table_csv(engine, metadata.tables["orders"], target, cancel=token)
    assert not target.exists()


def test_empty_table_exports_its_header(tmp_path) -> None:
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=":memory:"))
    with engine.begin() as conn:
        conn.execute(text("create table t (a integer primary key, b text)"))
        table = reflect_schema(engine).tables["t"]
        target = tmp_path / "t.csv"
    assert export_table_csv(engine, table, target) == 0
    assert target.read_text(encoding="utf-8").splitlines() == ["a,b"]
    assert table_to_csv(engine, table).splitlines() == ["a,b"]
    engine.dispose()


# -- import -------------------------------------------------------------------

_SAMPLE = "code,name,qty,zip,blank\n1,Pen,3,00123,\n2,Book,7,20100,\n3,Pen,,30200,\n"


def test_streaming_analysis_matches_the_row_based_helpers() -> None:
    header, rows = rows_from_csv(_SAMPLE)
    plan = analyze_csv(_SAMPLE)
    assert plan.header == header and plan.row_count == 3
    assert [(c.name, c.type) for c in plan.columns] == [
        (c.name, c.type) for c in infer_columns(header, rows)
    ]
    assert [c.type for c in plan.columns] == [
        "integer",
        "text",
        "integer",
        "text",
        "text",
    ]
    assert (
        plan.key_candidates == primary_key_candidates(header, rows) == ["code", "zip"]
    )
    for broken in ("", "a,a\n1,2\n", "a,b\n1\n"):
        with pytest.raises(ValueError):
            analyze_csv(broken)
    assert analyze_csv("a,b\n").key_candidates == []  # header only


def _csv_text(rows: int) -> str:
    return "id,name\n" + "".join(f"{i},Name {i}\n" for i in range(1, rows + 1))


def test_csv_import_loads_in_batches() -> None:
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=":memory:"))
    text_ = _csv_text(12_345)
    sql, _ = csv_create_table_ddl(engine.dialect, "people", text_, primary_key="id")
    loaded: list[int] = []
    execute_ddl(
        engine,
        sql,
        after_ddl=lambda conn: loaded.append(insert_csv_rows(conn, "people", text_)),
    )
    assert loaded == [12_345]
    with engine.connect() as conn:
        assert conn.execute(text("select count(*), max(id) from people")).one() == (
            12_345,
            12_345,
        )
    engine.dispose()


def test_cancelled_csv_import_creates_nothing() -> None:
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=":memory:"))
    text_ = _csv_text(12_345)
    sql, _ = csv_create_table_ddl(engine.dialect, "people", text_)
    token = CancelToken()
    batches: list[int] = []

    def load(conn) -> None:
        real_execute = conn.execute

        def counting(*args, **kwargs):
            batches.append(1)
            token.cancel()  # the user presses Stop after the first batch
            return real_execute(*args, **kwargs)

        conn.execute = counting
        try:
            insert_csv_rows(conn, "people", text_, cancel=token)
        finally:
            del conn.execute

    with pytest.raises(DDLFollowUpError, match="cancelled") as stopped:
        execute_ddl(engine, sql, after_ddl=load)
    assert stopped.value.object_kept is False and len(batches) == 1
    assert "people" not in reflect_schema(engine).tables
    engine.dispose()
