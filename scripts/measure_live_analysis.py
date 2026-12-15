"""Measure a live analysis on a large result: time, memory, freshness.

Builds a SQLite table of ``--rows`` readings (default 100,000), opens it as a
report with its analysis, and prints these measurements to standard output:

* query            - rereading the whole result from the database;
* build            - filtering, calculated column, statistics and chart;
* peak MB          - peak Python heap of a reread and build (``tracemalloc``);
* UI stall         - the longest the event loop was kept from running meanwhile;
* competing filters- ten filter changes 20 ms apart: how many results were
                     published, and that the last one is the one shown;
* slow fetch       - a reread superseded while the database is still answering:
                     it is cancelled and never replaces the newer result;
* input to paint   - in a real browser (``--browser``): from the last key typed
                     in the search box to the new row count on the panel.

    python scripts/measure_live_analysis.py [--rows 100000] [--browser]

The browser part needs Playwright (``pip install playwright`` and
``playwright install chromium``) and uses the harness of
``scripts/browser_acceptance.py``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from nicegui import core  # noqa: E402

from dbvisual.app.analysis.model import (  # noqa: E402
    AnalysisSpec,
    Chart,
    FieldRef,
    FormulaField,
    Series,
    Statistics,
)
from dbvisual.app.analysis.session import AnalysisSession  # noqa: E402
from dbvisual.app.analysis.sources import ReportSource  # noqa: E402
from dbvisual.app.report_service import ReportSpec  # noqa: E402
from dbvisual.core.connections import ConnectionConfig, build_engine  # noqa: E402
from dbvisual.core.introspect import reflect_schema  # noqa: E402

SQL = "SELECT id, station, taken, level, weight FROM reading ORDER BY id"
STATIONS = ["north", "south", "east", "west", "centre"]


def build_database(path: Path, rows: int) -> None:
    con = sqlite3.connect(path)
    con.execute(
        "create table reading (id integer primary key, station text, taken text, "
        "level real, weight real)"
    )
    con.executemany(
        "insert into reading values (?,?,?,?,?)",
        (
            (
                i,
                STATIONS[i % 5],
                f"2026-{1 + i % 12:02d}-{1 + i % 28:02d}",
                40 + (i * 37 % 300) / 10,
                1 + i % 7,
            )
            for i in range(1, rows + 1)
        ),
    )
    con.commit()
    con.close()


def analysis() -> AnalysisSpec:
    weighted = FormulaField(name="weighted", expression="level * weight", unit="dB")
    return AnalysisSpec(
        name="Load",
        formulas=[weighted],
        chart=Chart(
            type="column",
            x=FieldRef.source("station"),
            series=[Series(y=FieldRef.formula(weighted.id), aggregate="mean")],
        ),
        statistics=Statistics(
            fields=[FieldRef.source("level")], group_by=[FieldRef.source("station")]
        ),
    )


class Heartbeat:
    """Records the longest gap between two turns of the event loop."""

    def __init__(self) -> None:
        self.longest = 0.0
        self._task: asyncio.Task | None = None

    async def _run(self) -> None:
        last = time.perf_counter()
        while True:
            await asyncio.sleep(0.005)
            now = time.perf_counter()
            self.longest = max(self.longest, now - last - 0.005)
            last = now

    def __enter__(self) -> Heartbeat:
        self._task = asyncio.get_running_loop().create_task(self._run())
        return self

    def __exit__(self, *_exc) -> None:
        if self._task is not None:
            self._task.cancel()


async def measure(path: Path, rows: int) -> None:
    core.loop = asyncio.get_running_loop()
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=str(path)))
    metadata = reflect_schema(engine)
    report = ReportSpec(
        connection_id=1, source="custom", custom_sql=SQL, key_fields=["id"]
    )
    source = ReportSource({"id": 1, "name": "Load"}, engine, metadata, report)
    source.limit = None  # the whole result, as with the row limit raised
    session = AnalysisSession(source, analysis())
    published: list[tuple[int, int]] = []
    session.subscribe(
        lambda s: (
            s.snapshot
            and published.append(
                (s.snapshot.revision.generation, s.snapshot.revision.count)
            )
        )
    )
    session.analysis.refresh_seconds = 0

    # Reread and build.
    with Heartbeat() as beat:
        started = time.perf_counter()
        await session.refresh()
        total = time.perf_counter() - started
    assert session.snapshot.revision.count == rows, session.stale_reason
    started = time.perf_counter()
    loaded = await asyncio.to_thread(source.load, _token())
    query = time.perf_counter() - started
    del loaded
    with Heartbeat() as build_beat:
        started = time.perf_counter()
        await session.touch()
        build = time.perf_counter() - started
    print(f"rows                 {rows:,}")
    print(f"query                {query:.2f} s")
    print(
        f"build                {build:.2f} s   (UI stall {build_beat.longest * 1000:.0f} ms)"
    )
    print(
        f"reread + build       {total:.2f} s   (UI stall {beat.longest * 1000:.0f} ms)"
    )

    tracemalloc.start()
    await session.refresh()
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    print(f"peak heap            {peak / 1_048_576:.0f} MB")

    # Ten competing filters, 20 ms apart: the last one must be what is shown.
    published.clear()
    searches = [STATIONS[i % 5] for i in range(9)] + ["centre 2026-03"]
    with Heartbeat() as filter_beat:
        started = time.perf_counter()
        tasks = []
        for text in searches:
            source.search = text
            tasks.append(asyncio.create_task(session.touch()))
            await asyncio.sleep(0.02)
        await asyncio.gather(*tasks)
        settled = time.perf_counter() - started
    final = session.snapshot.revision
    expected = sum(
        1
        for i in range(1, rows + 1)
        if STATIONS[i % 5] == "centre" and f"2026-{1 + i % 12:02d}".endswith("-03")
    )
    assert final.count == expected, (final.count, expected)
    generations = [generation for generation, _count in published]
    assert generations == sorted(generations), "an older result was shown after a newer"
    assert published[-1] == (final.generation, expected)
    print(
        f"competing filters    10 requests, {len(published)} result(s) published, "
        f"last shown after {settled:.2f} s (UI stall {filter_beat.longest * 1000:.0f} ms)"
    )

    # A slow fetch: the database is busy for 2 s; a newer reread supersedes it.
    source.search = ""
    original = source.load
    gate = threading.Event()
    calls = {"n": 0, "cancelled_after": None}

    def slow(cancel):
        calls["n"] += 1
        if calls["n"] == 1:
            began = time.perf_counter()
            while not cancel.cancelled and time.perf_counter() - began < 2:
                time.sleep(0.005)
            if cancel.cancelled:
                calls["cancelled_after"] = time.perf_counter() - began
            gate.set()
        return original(cancel)

    source.load = slow
    first = asyncio.create_task(session.refresh())
    await asyncio.sleep(0.1)
    started = time.perf_counter()
    await session.refresh()
    newer = time.perf_counter() - started
    shown = session.snapshot.revision.generation
    await first
    assert session.snapshot.revision.generation == shown, "the slow result replaced it"
    assert calls["cancelled_after"] is not None, "the superseded read was not cancelled"
    print(
        f"slow fetch           superseded read cancelled after "
        f"{calls['cancelled_after'] * 1000:.0f} ms; newer result in {newer:.2f} s"
    )
    session.end()
    engine.dispose()


def _token():
    from dbvisual.core.rowstream import CancelToken

    return CancelToken()


_SEED = """
import sys
import platformdirs
folder, database = sys.argv[1], sys.argv[2]
platformdirs.user_data_dir = lambda *args, **kwargs: folder
from dbvisual.app import state as app_state
from dbvisual.app.report_service import ReportSpec
state = app_state.init_state(use_keyring=False)
cid = state.store.create_connection("load", "sqlite", database=database)
print(state.store.create_definition_in("Default", "report", "Load", ReportSpec(
    connection_id=cid, source="custom", custom_sql=sys.argv[3], key_fields=["id"],
).to_json()))
"""


def measure_browser(path: Path, rows: int) -> None:
    """Input-to-paint in Chromium: type a search, wait for the new row count."""
    sys.path.insert(0, str(REPO / "scripts"))
    import browser_acceptance as harness
    from playwright.sync_api import expect, sync_playwright

    app = harness.App()
    try:
        seeded = subprocess.run(
            [sys.executable, "-c", _SEED, str(app.data_dir), str(path), SQL],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        )
        report = seeded.stdout.split()[-1]
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1500, "height": 900})
            expect.set_options(timeout=120_000)
            started = time.perf_counter()
            harness.open_page(page, f"{app.url}/reports/{report}")
            page.get_by_label("Row limit").click()
            page.get_by_role("option", name="200,000 rows").click()
            page.get_by_role("button", name="Load data").click()
            expect(page.get_by_text(f"{rows} rows loaded.")).to_be_visible()
            print(
                f"browser: load        {time.perf_counter() - started:.1f} s (page, query, grid)"
            )
            started = time.perf_counter()
            page.get_by_role("button", name="Analyze", exact=True).click()
            panel = page.locator(".dbv-analysis")
            status = panel.get_by_role("status").filter(has_text="rows")
            expect(status).to_contain_text(f"All filtered rows · {rows:,} rows")
            expect(panel.locator(".nicegui-echart canvas").first).to_be_visible()
            print(
                f"browser: Analyze     {time.perf_counter() - started:.1f} s (first chart)"
            )
            search = page.get_by_placeholder("Search in the report...")
            timings = []
            for text in ("north", "south 2026-03", "east"):
                search.fill("")
                page.wait_for_timeout(1500)
                before = status.inner_text()
                search.click()
                page.keyboard.type(text[:-1])
                started = time.perf_counter()
                page.keyboard.type(text[-1])
                page.wait_for_function(
                    "([before, words]) => { const el = [...document.querySelectorAll("
                    "'.dbv-analysis [role=status]')].find(e => e.innerText.includes('rows'));"
                    " return el && el.innerText !== before && !el.innerText.includes(words); }",
                    arg=[before, f"{rows:,} rows"],
                    timeout=120_000,
                )
                timings.append(time.perf_counter() - started)
                # The navigation menu still answers while the panel recomputes.
            page.get_by_role("button", name="Menu", exact=True).click()
            print(
                "browser: input to paint  "
                + ", ".join(f"{t:.2f} s" for t in timings)
                + "  (last key of a search to the new row count on the panel)"
            )
            browser.close()
    finally:
        app.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    print(
        f"{platform.system()} {platform.release()}, {platform.machine()}, "
        f"{os.cpu_count()} logical CPUs, Python {platform.python_version()}, "
        f"SQLite {sqlite3.sqlite_version}"
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "load.db"
        build_database(path, args.rows)
        asyncio.run(measure(path, args.rows))
        if args.browser:
            measure_browser(path, args.rows)


if __name__ == "__main__":
    main()
