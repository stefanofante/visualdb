"""Measure memory, UI responsiveness and cancellation on a large table.

Builds a SQLite database with ``--rows`` rows (default one million) and times
the operations a user runs on big data: loading a report, opening a
master-detail editor, exporting a table and importing a CSV. For each it prints

* seconds          - wall time of the operation in a worker thread;
* peak MB          - peak Python heap during it (``tracemalloc``, separate run);
* UI stall ms      - the longest the event loop was kept from running while the
                     operation was in its worker thread (what a user feels as a
                     frozen window);
* cancel ms        - time from pressing cancel to the operation stopping.

    python scripts/measure_large_data.py [--rows 1000000]

The numbers recorded in docs/performance.md come from this script.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import platform
import sqlite3
import sys
import tempfile
import threading
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dbvisual.app.editor_query import count_rows, fetch_page  # noqa: E402
from dbvisual.app.query_builder import build_queryspec  # noqa: E402
from dbvisual.app.report_service import ReportSpec, load_report  # noqa: E402
from dbvisual.app.schema_service import (  # noqa: E402
    analyze_csv,
    csv_create_table_ddl,
    export_table_csv,
    insert_csv_rows,
)
from dbvisual.core.connections import ConnectionConfig, build_engine  # noqa: E402
from dbvisual.core.introspect import reflect_schema  # noqa: E402
from dbvisual.core.rowstream import Cancelled, CancelToken  # noqa: E402
from dbvisual.core.schema_ddl import DDLFollowUpError, execute_ddl  # noqa: E402


def build_database(path: Path, rows: int) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "create table orders (id integer primary key, customer text, city text, "
        "placed text, quantity integer, amount real, note text)"
    )
    cities = ["Rome", "Milan", "Turin", "Naples", "Bologna"]
    con.executemany(
        "insert into orders values (?,?,?,?,?,?,?)",
        (
            (
                i,
                f"Customer {i % 5000}",
                cities[i % 5],
                f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}",
                i % 17,
                round(i * 1.37 % 1000, 2),
                "note " * (i % 4),
            )
            for i in range(1, rows + 1)
        ),
    )
    con.commit()
    con.close()


def timed(work: Callable[[], Any]) -> tuple[float, Any]:
    start = time.perf_counter()
    result = work()
    return time.perf_counter() - start, result


def peak_mb(work: Callable[[], Any]) -> float:
    tracemalloc.start()
    try:
        work()
        return tracemalloc.get_traced_memory()[1] / 1e6
    finally:
        tracemalloc.stop()


async def _stall(work: Callable[[], Any]) -> float:
    """Longest gap (ms) between two turns of the event loop while ``work`` runs."""
    worst = 0.0
    done = False

    async def ticker() -> None:
        nonlocal worst
        while not done:
            before = time.perf_counter()
            await asyncio.sleep(0.005)
            worst = max(worst, (time.perf_counter() - before - 0.005) * 1000)

    task = asyncio.create_task(ticker())
    await asyncio.to_thread(work)
    done = True
    await task
    return worst


def ui_stall_ms(work: Callable[[], Any]) -> float:
    return asyncio.run(_stall(work))


def cancel_ms(work: Callable[[CancelToken], Any], after: float = 0.15) -> float | None:
    """Run ``work(token)`` in a thread, cancel after ``after`` s, time the stop."""
    token = CancelToken()
    stopped: list[float] = []

    def target() -> None:
        try:
            work(token)
        except (Cancelled, DDLFollowUpError):
            stopped.append(time.perf_counter())

    thread = threading.Thread(target=target)
    thread.start()
    time.sleep(after)
    pressed = time.perf_counter()
    token.cancel()
    thread.join()
    return (stopped[0] - pressed) * 1000 if stopped else None  # None: finished first


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rows", type=int, default=1_000_000)
    args = parser.parse_args()
    rows = args.rows

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        database = root / "big.db"
        print(f"Building {rows:,} rows…", flush=True)
        build_database(database, rows)
        engine = build_engine(
            ConnectionConfig(dialect="sqlite", database=str(database), must_exist=True)
        )
        metadata = reflect_schema(engine)
        table = metadata.tables["orders"]
        spec = build_queryspec(metadata, "orders", [c.name for c in table.c], [])
        report = ReportSpec(connection_id=1, spec=spec)
        csv_path = root / "export.csv"

        def measure(name: str, work, cancellable=None) -> None:
            seconds, _ = timed(work)
            memory = peak_mb(work)
            stall = ui_stall_ms(work)
            stop = cancel_ms(cancellable) if cancellable else None
            stop_text = (
                "-"
                if cancellable is None
                else ("finished first" if stop is None else f"{stop:8.0f}")
            )
            print(
                f"{name:<44} {seconds:8.2f} {memory:9.1f} {stall:10.0f} {stop_text:>14}",
                flush=True,
            )

        print(
            f"\n{platform.platform()}, Python {platform.python_version()}, "
            f"SQLite {sqlite3.sqlite_version}, {rows:,} rows\n"
        )
        print(
            f"{'operation':<44} {'seconds':>8} {'peak MB':>9} {'UI stall ms':>10} {'cancel ms':>14}"
        )
        measure(
            "report, all rows (no limit)",
            lambda: load_report(engine, metadata, report, limit=None),
            lambda token: load_report(
                engine, metadata, report, limit=None, cancel=token
            ),
        )
        measure(
            "report, default limit (50,000 rows)",
            lambda: load_report(engine, metadata, report),
        )
        measure(
            "master-detail open (page of 200 + count)",
            lambda: (
                fetch_page(engine, metadata, spec, {}, 0, 200),
                count_rows(engine, metadata, spec, {}),
            ),
        )
        measure(
            "master-detail, last page",
            lambda: fetch_page(engine, metadata, spec, {}, (rows - 1) // 200, 200),
        )
        measure(
            "export table to CSV file",
            lambda: export_table_csv(engine, table, csv_path),
            lambda token: export_table_csv(engine, table, csv_path, cancel=token),
        )

        export_table_csv(engine, table, csv_path)
        text = csv_path.read_text(encoding="utf-8")
        print(f"\nCSV of {len(text) / 1e6:.0f} MB held in memory by the upload\n")
        counter = iter(range(1_000_000))

        plan = analyze_csv(text)  # done once, when the file is chosen

        def do_import(token: CancelToken | None = None) -> None:
            name = f"imported_{next(counter)}"
            sql, _ = csv_create_table_ddl(
                engine.dialect, name, text, primary_key="id", plan=plan
            )
            execute_ddl(
                engine,
                sql,
                after_ddl=lambda conn: insert_csv_rows(
                    conn, name, text, plan=plan, cancel=token
                ),
            )

        measure("analyse CSV (types, key candidates)", lambda: analyze_csv(text))
        measure("import CSV (create table + load)", do_import, do_import)
        with csv_path.open(encoding="utf-8", newline="") as stream:
            assert sum(1 for _ in csv.reader(stream)) == rows + 1
        engine.dispose()


if __name__ == "__main__":
    main()
