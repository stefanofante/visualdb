"""The live link between an editor and its analysis views (LA-01, LA-03).

A scripted source stands in for the Sheet or Report editor, so every case fixes
what the database returns, how long the read takes and what the editor's draft
holds. The page-level cases at the end open the real Sheet and Report editors
with NiceGUI's simulated user.
"""

# ruff: noqa: F811 - the imported fixtures are requested by parameter name
from __future__ import annotations

import asyncio
import sqlite3
import threading
from typing import Any

import pytest
from nicegui import core

from dbvisual.app import main as app_main
from dbvisual.app import state as app_state
from dbvisual.app.analysis import session as live
from dbvisual.app.analysis.dataset import Draft, ViewState
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.analysis.persist import (
    delete_analysis,
    save_analysis,
    saved_analyses,
)
from dbvisual.app.analysis.session import AnalysisSession, get_session, live_sessions
from dbvisual.app.analysis.sources import ReportSource, default_analysis
from dbvisual.app.identity import set_identity
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.sheet_service import SheetSpec, resolve_saved_engine
from dbvisual.core.events import CrudEvent
from dbvisual.core.rowstream import Cancelled, CancelToken, Rows
from tests.test_ui_pages import _seed, user, user_data  # noqa: F401


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def no_sessions_left_behind():
    yield
    live.end_all("The test ended.")


@pytest.fixture
async def app_loop(monkeypatch):
    """Make the test's event loop the application's, as it is in the running app."""
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())


def _rows(*values: float) -> Rows:
    return Rows(
        ["id", "value"], [{"id": i, "value": v} for i, v in enumerate(values, 1)]
    )


class ScriptedSource:
    """An editor whose database answers are set by the test."""

    title, kind, definition_id, back_url = "Scripted", "sheet", 1, "/sheets/1"
    key_fields = ["id"]

    def __init__(self, *results: Rows | Exception) -> None:
        self.results = list(results)
        self.loads = 0
        self.tokens: list[CancelToken] = []
        self.gates: dict[int, threading.Event] = {}  # load number -> waits for it
        self.pending = Draft()
        self.view = ViewState()

    def hold(self, load_number: int) -> threading.Event:
        """Make the given read (1-based) wait until the returned event is set."""
        return self.gates.setdefault(load_number, threading.Event())

    def load(self, cancel: CancelToken) -> Rows:
        self.loads += 1
        number = self.loads
        self.tokens.append(cancel)
        result = self.results[min(number, len(self.results)) - 1]
        gate = self.gates.get(number)
        if gate is not None:
            gate.wait(5)
            if cancel.cancelled:
                raise Cancelled()
        if isinstance(result, Exception):
            raise result
        return result

    def draft(self) -> Draft:
        return self.pending

    def view_state(self) -> ViewState:
        return self.view

    def units(self) -> dict[str, str]:
        return {}

    def row_formulas(self, row: dict[str, Any]) -> None:
        return None


def _values(session: AnalysisSession) -> list[Any]:
    assert session.snapshot is not None
    return [row["value"] for row in session.snapshot.revision.rows]


async def _settle(condition, seconds: float = 3.0) -> None:
    """Wait until ``condition()`` holds; fail with its last state otherwise."""
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    assert condition()


# -- rereads and generations ---------------------------------------------------


@pytest.mark.anyio
async def test_a_reread_publishes_one_result_to_every_view(app_loop) -> None:
    session = AnalysisSession(ScriptedSource(_rows(1, 2, 3)), AnalysisSpec(name="A"))
    seen: dict[str, list[int]] = {"panel": [], "window": []}
    session.subscribe(lambda s: seen["panel"].append(s.generation))
    session.subscribe(lambda s: seen["window"].append(s.generation))

    await session.refresh()

    assert _values(session) == [1, 2, 3]
    assert session.snapshot.revision.describe() == "All filtered rows · 3 rows"
    assert not session.loading and session.stale_reason == ""
    assert session.last_refresh is not None
    # Both views were told the same things in the same order.
    assert seen["panel"] == seen["window"] and seen["panel"][-1] == session.generation


@pytest.mark.anyio
async def test_a_slow_reread_never_replaces_a_later_one(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(2))
    first_may_finish = source.hold(1)
    session = AnalysisSession(source, AnalysisSpec(name="A"))

    slow = asyncio.create_task(session.refresh())
    await _settle(lambda: source.loads == 1)
    await session.refresh()  # the later request: answered first
    assert _values(session) == [2]
    assert source.tokens[0].cancelled  # the older read was told to stop

    first_may_finish.set()
    await slow
    assert _values(session) == [2]
    assert not session.loading


@pytest.mark.anyio
async def test_an_edit_during_a_reread_does_not_lose_the_reread(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(5))
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()
    reread_may_finish = source.hold(2)

    reread = asyncio.create_task(session.refresh())
    await _settle(lambda: source.loads == 2)
    source.pending = Draft(updated={"[1]": {"value": 9}})
    await session.touch()  # the user edits a cell while the query runs
    assert _values(session) == [9] and session.snapshot.revision.preview

    reread_may_finish.set()
    await reread
    assert session.committed.rows == [{"id": 1, "value": 5}]
    assert _values(session) == [9]  # the draft still lies over the new rows
    assert not session.loading

    source.pending = Draft()  # discard
    await session.touch()
    assert _values(session) == [5] and not session.snapshot.revision.preview


@pytest.mark.anyio
async def test_a_failed_reread_marks_the_result_stale_and_is_retried(app_loop) -> None:
    source = ScriptedSource(_rows(1), RuntimeError("database is locked"), _rows(3))
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()

    await session.refresh()
    assert "database is locked" in session.stale_reason
    assert _values(session) == [1]  # the last good result stays on screen
    assert not session.loading

    await session.refresh()
    assert session.stale_reason == "" and _values(session) == [3]


@pytest.mark.anyio
async def test_rows_loaded_by_the_editor_replace_a_running_reread(app_loop) -> None:
    source = ScriptedSource(_rows(1))
    gate = source.hold(1)
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    reread = asyncio.create_task(session.refresh())
    await _settle(lambda: source.loads == 1)

    await session.install(_rows(7, 8))
    assert _values(session) == [7, 8] and not session.loading
    assert source.tokens[0].cancelled

    gate.set()
    await reread
    assert _values(session) == [7, 8]


@pytest.mark.anyio
async def test_scope_and_filters_come_from_the_editor(app_loop) -> None:
    source = ScriptedSource(_rows(10, 20, 30))
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()

    source.view = ViewState(selected_keys=frozenset({"[2]", "[3]"}))
    session.analysis.scope = "selected"
    await session.touch()
    assert _values(session) == [20, 30]
    assert session.snapshot.revision.describe().startswith(
        "Selected rows · 2 rows of 3 matching"
    )

    source.view = ViewState(search="10")
    session.analysis.scope = "all"
    await session.touch()
    assert _values(session) == [10]


@pytest.mark.anyio
async def test_quick_filter_changes_on_a_large_result_cost_two_computations(
    app_loop, monkeypatch
) -> None:
    rows = Rows(
        ["id", "value"], [{"id": i, "value": i % 10} for i in range(1, 6001)]
    )  # above the size computed in a worker thread
    source = ScriptedSource(rows)
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()
    built: list[str] = []
    original = session._build
    first_started, first_may_finish = threading.Event(), threading.Event()

    def counting(generation, draft, view, analysis):
        built.append(view.search)
        if len(built) == 1:
            first_started.set()
            first_may_finish.wait(30)  # the first computation is a slow one
        return original(generation, draft, view, analysis)

    monkeypatch.setattr(session, "_build", counting)
    shown: list[str] = []
    session.subscribe(lambda s: shown.append(s.snapshot.view.search))

    # The first change starts a computation, which is held in its worker thread.
    source.view = ViewState(search="0")
    requests = [asyncio.create_task(session.touch())]
    assert await asyncio.to_thread(first_started.wait, 30)
    # Nine more changes arrive while it is still running.
    for number in range(1, 10):
        source.view = ViewState(search=str(number))
        requests.append(asyncio.create_task(session.touch()))
        await asyncio.sleep(0)
    assert built == ["0"] and shown == []
    first_may_finish.set()
    await asyncio.gather(*requests)

    # One computation was under way; one more followed, with the last state.
    assert built == ["0", "9"], built
    assert shown == ["9"]  # the superseded result was never shown
    # Everyone who asked got the result of the latest state.
    assert session.snapshot.view.search == "9"
    assert [r["value"] for r in session.snapshot.revision.rows[:2]] == [9, 9]

    # A caller that is cancelled does not take the result away from the others.
    source.view = ViewState(search="3")
    first = asyncio.create_task(session.touch())
    second = asyncio.create_task(session.touch())
    await asyncio.sleep(0)  # both have started; neither has finished
    first.cancel()
    await second
    assert session.snapshot.view.search == "3"

    # A small result is ready when the call returns: no turn of the loop passes
    # in which the old result is still the current one.
    small = AnalysisSession(ScriptedSource(_rows(1, 2)), AnalysisSpec(name="B"))
    await small.refresh()
    small.source.view = ViewState(search="2")
    pending = small.touch()
    with pytest.raises(StopIteration):
        pending.send(None)  # ran to its end without yielding
    assert _values(small) == [2]


# -- timed rereads, commits, lifetime ------------------------------------------


@pytest.mark.anyio
async def test_timed_rereads_run_only_while_a_view_is_open(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(2))
    session = AnalysisSession(source, AnalysisSpec(name="A", refresh_seconds=1))
    await session.refresh()
    assert session._timer is None  # nobody is looking: nothing runs

    unsubscribe = session.subscribe(lambda _s: None)
    assert session._timer is not None
    await _settle(lambda: source.loads >= 2 and not session.loading, seconds=4)
    assert _values(session) == [2]  # a change made elsewhere, found by the timer

    timer = session._timer
    unsubscribe()
    assert session._timer is None
    await asyncio.sleep(0)
    assert timer.cancelled() or timer.done()


@pytest.mark.anyio
async def test_disabling_timed_rereads_cancels_the_pending_read(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(2))
    session = AnalysisSession(source, AnalysisSpec(name="A", refresh_seconds=1))
    await session.refresh()
    unsubscribe = session.subscribe(lambda _s: None)
    try:
        await asyncio.sleep(0)  # let the timer start its first countdown
        session.set_refresh_interval(0)
        await asyncio.sleep(1.2)
        assert source.loads == 1
        assert _values(session) == [1]
        await session.refresh()
        assert _values(session) == [2]
    finally:
        unsubscribe()


@pytest.mark.anyio
async def test_shorter_interval_restarts_the_countdown(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(2))
    session = AnalysisSession(source, AnalysisSpec(name="A", refresh_seconds=3600))
    await session.refresh()
    unsubscribe = session.subscribe(lambda _s: None)
    try:
        await asyncio.sleep(0)
        session.set_refresh_interval(1)
        await _settle(lambda: source.loads == 2 and not session.loading, seconds=4)
        assert _values(session) == [2]
    finally:
        unsubscribe()


@pytest.mark.anyio
async def test_a_commit_in_the_application_rereads_from_any_thread(app_loop) -> None:
    source = ScriptedSource(_rows(1), _rows(2))
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()

    # The REST API and background saves commit outside the event loop's thread.
    worker = threading.Thread(target=live._on_commit, args=(CrudEvent("updated", "t"),))
    worker.start()
    worker.join()
    await _settle(lambda: source.loads == 2 and not session.loading)
    assert _values(session) == [2]


def test_a_commit_without_a_running_application_is_ignored(monkeypatch) -> None:
    monkeypatch.setattr(core, "loop", None)
    source = ScriptedSource(_rows(1))
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    try:
        live._on_commit(CrudEvent("created", "t"))  # a script, or the CLI
        assert source.loads == 0
    finally:
        session.end()


@pytest.mark.anyio
async def test_ending_a_session_tells_every_view_and_leaves_nothing_running(
    app_loop,
) -> None:
    source = ScriptedSource(_rows(1))
    gate = source.hold(2)
    session = AnalysisSession(source, AnalysisSpec(name="A"))
    await session.refresh()
    told: list[tuple[bool, str]] = []
    session.subscribe(lambda s: told.append((s.ended, s.stale_reason)))
    reread = asyncio.create_task(session.refresh())
    await _settle(lambda: source.loads == 2)
    told.clear()

    session.end()

    assert told == [(True, "The source editor was closed.")]
    assert session.subscribers == 0 and session._timer is None
    assert source.tokens[1].cancelled
    assert get_session(session.id) is None and session not in live_sessions()
    gate.set()
    await reread
    loads = source.loads
    session.request(reload=True)
    await session.refresh()
    await session.touch()
    await asyncio.sleep(0.05)
    assert source.loads == loads and told == [(True, "The source editor was closed.")]


@pytest.mark.anyio
async def test_a_view_that_fails_does_not_stop_the_others(app_loop) -> None:
    session = AnalysisSession(ScriptedSource(_rows(1)), AnalysisSpec(name="A"))
    reached: list[int] = []

    def broken(_session) -> None:
        raise RuntimeError("the page of this view is gone")

    session.subscribe(broken)
    session.subscribe(lambda s: reached.append(s.generation))
    await session.refresh()
    assert reached and _values(session) == [1]


# -- saved analyses ------------------------------------------------------------


def _chart_analysis(name: str) -> AnalysisSpec:
    return AnalysisSpec(
        name=name,
        chart=Chart(
            type="column",
            x=FieldRef.source("name"),
            series=[Series(y=FieldRef.source("salary"), aggregate="sum")],
        ),
    )


def test_saving_adds_then_replaces_by_id_and_keeps_the_query(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    definition = state.store.get_definition(ids["sheet"])
    before = SheetSpec.from_json(definition["queryspec_json"])
    analysis = _chart_analysis("Salaries")

    assert save_analysis(state, definition, analysis) is None
    assert [a.name for a in saved_analyses(state, ids["sheet"])] == ["Salaries"]
    # The editor's copy of the row follows, so its own later saves still match.
    stored = state.store.get_definition(ids["sheet"])
    assert definition["queryspec_json"] == stored["queryspec_json"]

    analysis.name = "Salaries by person"
    analysis.refresh_seconds = 30
    assert save_analysis(state, definition, analysis) is None
    saved = saved_analyses(state, ids["sheet"])
    assert [(a.id, a.name, a.refresh_seconds) for a in saved] == [
        (analysis.id, "Salaries by person", 30)
    ]

    after = SheetSpec.from_json(
        state.store.get_definition(ids["sheet"])["queryspec_json"]
    )
    assert after.spec == before.spec and after.formulas == before.formulas
    assert after.totals == before.totals


def test_saving_does_not_overwrite_a_change_made_in_another_window(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    mine = state.store.get_definition(ids["report"])
    theirs = state.store.get_definition(ids["report"])
    assert save_analysis(state, theirs, _chart_analysis("Theirs")) is None

    # ``mine`` still holds the old text, but saving reads the stored one again:
    # both analyses are kept and neither window's work is lost.
    assert save_analysis(state, mine, _chart_analysis("Mine")) is None
    assert [a.name for a in saved_analyses(state, ids["report"])] == ["Theirs", "Mine"]


def test_an_analysis_of_a_missing_field_is_refused_with_the_reason(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    definition = state.store.get_definition(ids["sheet"])
    wrong = _chart_analysis("Wrong")
    wrong.chart.series[0].y = FieldRef.source("no_such_field")

    problem = save_analysis(state, definition, wrong)

    assert problem is not None and "no_such_field" in problem
    assert saved_analyses(state, ids["sheet"]) == []


def test_deleting_an_analysis_and_a_definition_that_is_gone(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    definition = state.store.get_definition(ids["report"])
    keep, drop = _chart_analysis("Keep"), _chart_analysis("Drop")
    assert save_analysis(state, definition, keep) is None
    assert save_analysis(state, definition, drop) is None

    assert delete_analysis(state, definition, drop.id) is None
    assert [a.name for a in saved_analyses(state, ids["report"])] == ["Keep"]

    state.store.delete_definition(ids["report"])
    assert saved_analyses(state, ids["report"]) == []
    assert save_analysis(state, definition, keep) == "This definition no longer exists."


# -- sources -------------------------------------------------------------------


def test_the_first_chart_uses_a_number_by_a_category_and_never_the_key() -> None:
    rows = Rows(
        ["id", "city", "amount"],
        [
            {"id": 1, "city": "Rome", "amount": 2.5},
            {"id": 2, "city": "Pisa", "amount": 4},
        ],
    )
    chart = default_analysis(rows, ["id"], "Analysis 1").chart
    assert chart.type == "column" and chart.x == FieldRef.source("city")
    assert [s.y for s in chart.series] == [FieldRef.source("amount")]

    only_numbers = Rows(["id", "amount"], [{"id": 1, "amount": 2.5}])
    chart = default_analysis(only_numbers, ["id"], "Analysis 1").chart
    assert chart.type == "histogram" and chart.x is None

    assert default_analysis(Rows(["id"], []), ["id"], "A").chart.series == []


def test_a_report_source_rereads_with_the_page_parameters_and_limit(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    engine, metadata = resolve_saved_engine(
        state.store.get_connection(ids["connection"]), state.secrets
    )
    definition = state.store.get_definition(ids["custom"])
    report = ReportSpec.from_json(definition["queryspec_json"])
    source = ReportSource(definition, engine, metadata, report)

    assert source.key_fields == []  # custom SQL: no key is assumed
    assert not source.draft()  # a report has no unsaved data
    assert [r["name"] for r in source.load(CancelToken()).rows] == ["Ann", "Bob"]

    source.limit = 1
    limited = source.load(CancelToken())
    assert len(limited.rows) == 1 and limited.truncated

    # Another program changes the database: the next read sees it.
    con = sqlite3.connect(user_data / "shop.db")
    con.execute("update employee set name = 'Anna' where id = 1")
    con.commit()
    con.close()
    source.limit = None
    assert [r["name"] for r in source.load(CancelToken()).rows] == ["Anna", "Bob"]


def test_a_builder_report_has_stable_keys_only_with_its_primary_key(user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    engine, metadata = resolve_saved_engine(
        state.store.get_connection(ids["connection"]), state.secrets
    )
    definition = state.store.get_definition(ids["report"])

    with_key = ReportSpec(
        connection_id=ids["connection"],
        spec=build_queryspec(metadata, "employee", ["id", "name", "salary"], []),
    )
    assert ReportSource(definition, engine, metadata, with_key).key_fields == ["id"]

    # The key was taken out of the query: rows cannot be told apart reliably.
    spec = with_key.spec
    without_key = ReportSpec(
        connection_id=ids["connection"],
        spec=spec.model_copy(
            update={"columns": [c for c in spec.columns if c.name != "id"]}
        ),
    )
    assert ReportSource(definition, engine, metadata, without_key).key_fields == []


# -- the real editors, with a simulated user ------------------------------------


@pytest.mark.anyio
async def test_analyze_opens_on_a_sheet_without_touching_it(user, user_data) -> None:
    ids = _seed(user_data)
    await user.open(f"/sheets/{ids['sheet']}")
    await user.should_see("Page 1 · 2 rows")
    assert live_sessions() == []  # nothing runs until Analyze is used

    user.find("Analyze").click()
    await user.should_see("All filtered rows · 2 rows")
    for tab in ("Charts", "Statistics", "Formulas"):
        await user.should_see(tab)
    await user.should_see("Page 1 · 2 rows")  # the editor is still there

    (session,) = live_sessions()
    editor = user.client
    assert session.source.kind == "sheet" and session.source.key_fields == ["id"]
    # The sheet's own formula column is part of the analysed rows.
    assert [r["double"] for r in session.snapshot.revision.rows] == [21, 40.5]
    assert session.snapshot.plot.option is not None  # a first chart, no Generate

    # The editor page goes away (the simulated user keeps old pages, a browser
    # does not): the live link ends with it.
    await user.open("/sheets")
    editor.delete()
    assert session.ended and live_sessions() == []


@pytest.mark.anyio
async def test_the_detached_view_follows_the_session_until_it_ends(
    user, user_data
) -> None:
    ids = _seed(user_data)
    await user.open(f"/reports/{ids['report']}")
    await user.should_see("2 rows loaded.")
    user.find("Analyze").click()
    await user.should_see("All filtered rows · 2 rows")
    (session,) = live_sessions()

    # Without a unique key the selection cannot be followed: the panel says so.
    await user.should_not_see("has no unique key")
    session.source.key_fields = []
    session.analysis.scope = "selected"
    await session.touch()
    await user.should_see("Selected rows · 0 rows of 2 matching")
    await user.should_see("This result has no unique key")
    session.source.key_fields = ["id"]
    session.analysis.scope = "all"
    await session.touch()

    await user.open(f"/analysis/{session.id}")
    await user.should_see("Live analysis of this report")
    await user.should_see("All filtered rows · 2 rows")
    assert session.subscribers >= 1 and not session.ended

    # A new local identity must not see what was read under the old one.
    set_identity("someone.else@example.org")
    assert session.ended and get_session(session.id) is None
    await user.open(f"/analysis/{session.id}")
    await user.should_see("This analysis is no longer live")

    await user.open("/analysis/not-a-session")
    await user.should_see("This analysis is no longer live")


@pytest.mark.anyio
async def test_a_saved_analysis_reopens_from_the_analyze_menu(user, user_data) -> None:
    ids = _seed(user_data)
    state = app_state.get_state()
    definition = state.store.get_definition(ids["report"])
    saved = _chart_analysis("Salaries by person")
    saved.scope = "all"
    assert save_analysis(state, definition, saved) is None

    await user.open(f"/reports/{ids['report']}")
    await user.should_see("2 rows loaded.")
    user.find("Analyze").click()
    await user.should_see("All filtered rows · 2 rows")
    (session,) = live_sessions()
    assert session.analysis.id == saved.id and not session.dirty
    assert session.analysis.chart.x == FieldRef.source("name")


def test_bootstrap_registers_the_commit_listener_once(user_data) -> None:
    from dbvisual.core import events

    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    assert events._dispatchers.count(live._on_commit) == 1
