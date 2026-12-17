"""Notebook files, the reviewed write and the runtime of an open notebook (LA-13).

The runtime cases start a real kernel process and read a real SQLite database
through the saved sheet and report of the page tests.
"""

# ruff: noqa: F811 - the imported fixtures are requested by parameter name
from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
from decimal import Decimal

import pytest
from nicegui import core

from dbvisual import i18n
from dbvisual.app import state as app_state
from dbvisual.app.analysis import session as live
from dbvisual.app.analysis.model import AnalysisSpec
from dbvisual.app.analysis.dataset import ViewState
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.identity import set_identity
from dbvisual.app.notebook_runtime import (
    NotebookRuntime,
    _Run,
    close_all,
    open_runtime,
    open_saved_source,
    published_plot,
)
from dbvisual.app.notebook_store import (
    check_name,
    create_notebook,
    delete_notebook,
    import_notebook,
    list_notebooks,
    load_notebook,
    notebooks_dir,
    rename_notebook,
    save_notebook,
)
from dbvisual.app.notebook_write import WriteError, commit, prepare
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.notebook.document import (
    PUBLISHED_MIME,
    TABLE_MIME,
    Cell,
    Notebook,
    NotebookError,
    from_ipynb,
    to_ipynb,
)
from dbvisual.core.rowstream import Rows
from dbvisual.notebook import wire
from tests.test_analysis_session import ScriptedSource
from tests.test_ui_pages import _seed, user_data  # noqa: F401


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def app_loop(monkeypatch):
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())
    yield
    close_all()
    live.end_all("The test ended.")


async def _until(condition, seconds: float = 30.0) -> None:
    for _ in range(int(seconds / 0.02)):
        if condition():
            return
        await asyncio.sleep(0.02)
    assert condition()


def _texts(cell: Cell) -> str:
    """Everything a cell shows as text, in order."""
    parts = []
    for output in cell.outputs:
        if output["output_type"] == "stream":
            parts.append(output["text"])
        elif output["output_type"] == "error":
            parts.append(f"{output['ename']}: {output['evalue']}")
        else:
            parts.append(output["data"].get("text/plain", ""))
    return "".join(parts)


def _runtime(binding: dict | None, *sources: str, session=None) -> NotebookRuntime:
    notebook = Notebook(cells=[Cell(source=text) for text in sources], source=binding)
    return open_runtime(app_state.get_state(), "Test", notebook, session)


async def _run(runtime: NotebookRuntime, *cells: Cell) -> None:
    await runtime.run_cells([cell.id for cell in cells or runtime.notebook.cells])
    await _until(lambda: runtime.state in ("idle", "dead") and not runtime.running_cell)


# -- the .ipynb form --------------------------------------------------------------


def _jupyter_file() -> str:
    """A notebook as Jupyter writes it, with outputs DBVisual does not show."""
    return json.dumps(
        {
            "nbformat": 4,
            "nbformat_minor": 5,
            "metadata": {
                "kernelspec": {"name": "python3", "display_name": "Python 3 (ipykernel)"},
                "widgets": {"state": {}},
                "dbvisual": {"source": {"kind": "report", "definition_id": 7}},
            },
            "cells": [
                {"cell_type": "markdown", "id": "intro", "metadata": {},
                 "source": ["# Title\n", "<script>alert(1)</script>"]},
                {"cell_type": "code", "id": "calc", "execution_count": 3,
                 "metadata": {"dbvisual": {"reactive": True}, "tags": ["x"]},
                 "source": "print('hi')\n1 + 1",
                 "outputs": [
                     {"output_type": "stream", "name": "stdout", "text": ["hi\n"]},
                     {"output_type": "execute_result", "execution_count": 3,
                      "metadata": {},
                      "data": {"text/plain": ["2"],
                               "text/html": "<b onclick='x()'>2</b>",
                               "application/javascript": "alert(1)"}},
                     {"output_type": "display_data", "metadata": {},
                      "data": {"application/javascript": "alert(2)"}},
                     {"output_type": "display_data", "metadata": {},
                      "data": {"image/png": "iVBORw0KGgo=\n", "text/plain": "<img>"}},
                     {"output_type": "error", "ename": "ValueError", "evalue": "bad",
                      "traceback": ["Traceback", "ValueError: bad"]},
                     {"output_type": "update_display_data", "data": {}},
                 ]},
                {"cell_type": "raw", "metadata": {}, "source": "raw text"},
                {"cell_type": "code", "id": "calc", "metadata": {}, "source": [],
                 "execution_count": None, "outputs": []},
            ],
        }
    )  # fmt: skip


def test_a_jupyter_notebook_is_read_without_anything_that_could_run() -> None:
    notebook = from_ipynb(_jupyter_file())

    assert [c.kind for c in notebook.cells] == ["markdown", "code", "markdown", "code"]
    assert notebook.cells[0].source == "# Title\n<script>alert(1)</script>"  # as text
    assert notebook.source == {"kind": "report", "definition_id": 7}
    code = notebook.cells[1]
    assert (code.source, code.execution_count, code.reactive) == (
        "print('hi')\n1 + 1",
        3,
        True,
    )
    kinds = [(o["output_type"], sorted(o.get("data", {}))) for o in code.outputs]
    assert kinds == [
        ("stream", []),
        ("execute_result", ["text/plain"]),  # the HTML and the script are gone
        ("display_data", ["image/png", "text/plain"]),
        ("error", []),
    ]
    assert "javascript" not in json.dumps(code.outputs) and "onclick" not in json.dumps(
        code.outputs
    )
    # Two cells shared an id: each cell is distinct afterwards.
    assert len({c.id for c in notebook.cells}) == 4


def test_a_notebook_survives_save_and_reopen_and_stays_a_jupyter_file() -> None:
    first = from_ipynb(_jupyter_file())
    text = to_ipynb(first)
    again = from_ipynb(text)

    assert [(c.kind, c.source, c.outputs, c.execution_count, c.reactive, c.id)
            for c in again.cells] == [
        (c.kind, c.source, c.outputs, c.execution_count, c.reactive, c.id)
        for c in first.cells
    ]  # fmt: skip
    assert again.source == first.source and to_ipynb(again) == text

    raw = json.loads(text)
    assert (raw["nbformat"], raw["nbformat_minor"]) == (4, 5)
    assert raw["metadata"]["kernelspec"]["display_name"] == "Python 3 (ipykernel)"
    assert "widgets" in raw["metadata"]  # other tools' settings are written back
    code = raw["cells"][1]
    assert code["source"] == ["print('hi')\n", "1 + 1"] and code["execution_count"] == 3
    assert code["outputs"][0] == {
        "output_type": "stream",
        "name": "stdout",
        "text": ["hi\n"],
    }
    assert code["metadata"] == {"dbvisual": {"reactive": True}}
    assert set(raw["cells"][0]) == {"cell_type", "id", "metadata", "source"}


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("not json", "not a notebook file"),
        ("[1, 2]", "no format number"),
        ('{"nbformat": 3, "worksheets": []}', "uses format 3"),
        ('{"nbformat": 4}', "no list of cells"),
    ],
)
def test_a_file_that_is_not_a_format_4_notebook_is_refused(text, reason) -> None:
    with pytest.raises(NotebookError, match=reason):
        from_ipynb(text)


def test_stored_tables_and_published_results_are_reduced_to_data() -> None:
    hostile = {
        "nbformat": 4, "nbformat_minor": 5, "metadata": {"dbvisual": {"source": {"kind": "x"}}},
        "cells": [{"cell_type": "code", "metadata": {}, "source": "", "outputs": [
            {"output_type": "display_data", "data": {
                TABLE_MIME: {"fields": ["a", "b"], "rows": [[1, None], ["only one"], "x"],
                             "total": "many", ":formatter": "alert(1)"},
                PUBLISHED_MIME: {"name": "N", "fields": ["x", "y"], "rows": [[1, 2], [3]],
                                 "x": "nope", "y": ["y", "ghost"], "kind": "evil",
                                 "option": {":formatter": "alert(1)"}}}},
            {"output_type": "display_data", "data": {TABLE_MIME: "not a table"}},
        ]}],
    }  # fmt: skip

    notebook = from_ipynb(json.dumps(hostile))

    assert notebook.source is None  # not a sheet or report with a number
    (output,) = notebook.cells[0].outputs
    assert output["data"][TABLE_MIME] == {
        "fields": ["a", "b"], "units": {}, "rows": [["1", ""]], "total": 1,
    }  # fmt: skip
    published = output["data"][PUBLISHED_MIME]
    assert published == {
        "name": "N", "title": "", "fields": ["x", "y"], "units": {}, "rows": [[1, 2]],
        "total": 1, "x": None, "y": ["y"], "kind": "line",
        "input": None, "row_keys": [],
    }  # fmt: skip
    assert ":formatter" not in json.dumps(notebook.cells[0].outputs)


def test_published_input_links_stay_aligned_when_malformed_rows_are_removed():
    from dbvisual.notebook.document import _clean_published

    result = _clean_published(
        dict(
            name="linked",
            fields=["x"],
            rows=[[1], ["bad", "shape"], [3]],
            row_keys=[["[1]"], ["[2]"], ["[3]"]],
            input=dict(
                fields=["id"],
                rows=[[1], ["bad", "shape"], [3]],
                keys=["[1]", "[2]", "[3]"],
            ),
        )
    )
    assert result["rows"] == [[1], [3]]
    assert result["row_keys"] == [["[1]"], ["[3]"]]
    assert result["input"]["keys"] == ["[1]", "[3]"]


# -- files --------------------------------------------------------------------------


def test_notebooks_are_files_in_the_data_folder(user_data) -> None:
    assert create_notebook("Tonal check") == "Tonal check"
    assert (notebooks_dir() / "Tonal check.ipynb").is_file()
    assert notebooks_dir().parent == user_data
    with pytest.raises(NotebookError, match="already exists"):
        create_notebook("Tonal check")

    notebook = load_notebook("Tonal check")
    assert [c.kind for c in notebook.cells] == ["code"]
    notebook.cells.append(Cell(kind="markdown", source="résumé"))
    save_notebook("Tonal check", notebook)
    assert load_notebook("Tonal check").cells[1].source == "résumé"
    assert not list(notebooks_dir().glob("*.part"))  # the temporary file is gone

    assert rename_notebook("Tonal check", "Tonal 2026") == "Tonal 2026"
    assert [info.name for info in list_notebooks()] == ["Tonal 2026"]
    with pytest.raises(NotebookError, match="no notebook named"):
        load_notebook("Tonal check")
    delete_notebook("Tonal 2026")
    assert list_notebooks() == []


@pytest.mark.parametrize(
    "name",
    ["", "  ", "../evil", "a/b", "a\\b", "CON", "nul.txt", ".hidden", "x" * 81, "a:b"],
)
def test_a_name_cannot_leave_the_folder_or_break_a_file_system(user_data, name) -> None:
    with pytest.raises(NotebookError):
        check_name(name)
    with pytest.raises(NotebookError):
        create_notebook(name)
    assert list(user_data.rglob("*.ipynb")) == []


def test_import_checks_the_file_and_never_overwrites(user_data) -> None:
    content = _jupyter_file().encode("utf-8")
    assert import_notebook("Analysis.ipynb", content) == "Analysis"
    assert import_notebook("C:\\fake\\..\\Analysis.ipynb", content) == "Analysis 2"
    assert import_notebook("???.ipynb", b"\xef\xbb\xbf" + content) == "Notebook"
    assert len(list_notebooks()) == 3
    # What is stored is the cleaned notebook.
    assert "javascript" not in (notebooks_dir() / "Analysis.ipynb").read_text("utf-8")

    for bad in (b"\xff\xfe", b"{}", b'{"nbformat": 3}'):
        with pytest.raises(NotebookError):
            import_notebook("bad.ipynb", bad)
    assert len(list_notebooks()) == 3


# -- the reviewed write ---------------------------------------------------------------


def _engine(ids):
    state = app_state.get_state()
    return resolve_saved_engine(
        state.store.get_connection(ids["connection"]), state.secrets
    )


def _departments(user_data) -> list[tuple]:
    con = sqlite3.connect(user_data / "shop.db")
    try:
        return con.execute("select id, name from department order by id").fetchall()
    finally:
        con.close()


def test_a_proposal_lists_additions_and_changes_and_writes_them_together(
    user_data,
) -> None:
    ids = _seed(user_data)
    engine, metadata = _engine(ids)
    rows = [
        {"id": 1, "name": "Sales"},  # as stored
        {"id": 2, "name": "Support"},  # changed
        {"id": 3, "name": "Lab"},  # new
    ]
    proposal = prepare(engine, metadata, "department", ["id"], ["id", "name"], rows)

    assert proposal.summary == "1 row to add, 1 row to change, 1 already stored"
    change = next(c for c in proposal.changes if c.kind == "update")
    assert (change.key, change.before, change.values) == (
        {"id": 2}, {"name": "Service"}, {"name": "Support"},
    )  # fmt: skip
    assert _departments(user_data) == [(1, "Sales"), (2, "Service")]  # nothing yet

    commit(engine, proposal)
    assert _departments(user_data) == [(1, "Sales"), (2, "Support"), (3, "Lab")]


def test_a_row_changed_after_the_review_cancels_the_whole_write(user_data) -> None:
    ids = _seed(user_data)
    engine, metadata = _engine(ids)
    rows = [{"id": 3, "name": "Lab"}, {"id": 2, "name": "Support"}]
    proposal = prepare(engine, metadata, "department", ["id"], ["id", "name"], rows)

    con = sqlite3.connect(user_data / "shop.db")
    con.execute("update department set name = 'Field service' where id = 2")
    con.commit()
    con.close()

    with pytest.raises(WriteError, match="changed in the database after this review"):
        commit(engine, proposal)
    # The addition that came before the conflicting row was rolled back too.
    assert _departments(user_data) == [(1, "Sales"), (2, "Field service")]


def test_a_database_refusal_writes_nothing(user_data) -> None:
    ids = _seed(user_data)
    engine, metadata = _engine(ids)
    rows = [{"id": 3, "name": "Lab"}, {"id": 4, "name": None}]  # name is NOT NULL
    proposal = prepare(engine, metadata, "department", ["id"], ["id", "name"], rows)
    with pytest.raises(WriteError, match="refused the write, so nothing was written"):
        commit(engine, proposal)
    assert _departments(user_data) == [(1, "Sales"), (2, "Service")]


@pytest.mark.parametrize(
    ("table", "key", "fields", "rows", "reason"),
    [
        ("nowhere", ["id"], ["id"], [], "There is no table “nowhere”"),
        ("department", ["name"], ["id", "name"], [], "must be the primary key"),
        ("department", ["id"], ["id", "colour"], [], "no column named colour"),
        ("department", ["id"], ["id", "name"], [{"id": None, "name": "x"}], "empty key"),
        (
            "department", ["id"], ["id", "name"],
            [{"id": 5, "name": "a"}, {"id": 5, "name": "b"}], "repeats the key id=5",
        ),
        ("employee", ["id"], ["id", "hired"], [{"id": 1, "hired": "soon"}], "Row 1"),
    ],
)  # fmt: skip
def test_a_proposal_that_breaks_a_rule_is_refused_with_the_reason(
    user_data, table, key, fields, rows, reason
) -> None:
    ids = _seed(user_data)
    engine, metadata = _engine(ids)
    with pytest.raises(WriteError, match=reason):
        prepare(engine, metadata, table, key, fields, rows)


# -- the runtime, with a real kernel ----------------------------------------------------


@pytest.mark.anyio
async def test_opening_a_notebook_starts_nothing(app_loop, user_data) -> None:
    ids = _seed(user_data)
    runtime = _runtime({"kind": "report", "definition_id": ids["custom"]}, "x = 1")

    assert runtime.state == "stopped" and runtime._client is None
    assert runtime.notebook.cells[0].execution_count is None
    assert live.live_sessions() == []  # the input is not even read
    assert (
        "Custom" in runtime.input_text and "read when a cell asks" in runtime.input_text
    )

    caption = runtime.input_text
    for language in i18n.LANGUAGES:
        rendered = i18n.render_value(caption, language)
        assert i18n.catalog(language)["workspace.nb_on_request"] in rendered
        assert i18n.catalog(language)["navigation.ee45c30326b7"] in rendered
        assert "Custom" in rendered


@pytest.mark.anyio
async def test_cells_run_in_order_and_run_all_stops_at_the_first_error(
    app_loop, user_data
) -> None:
    _seed(user_data)
    runtime = _runtime(None, "a = 2", "print(a * 21)", "1 / 0", "print('never')", "")
    one, two, three, four, empty = runtime.notebook.cells
    seen: list[str] = []
    runtime.listeners.append(lambda what, cell: seen.append(runtime.state))

    await _run(runtime)

    assert (one.execution_count, two.execution_count, three.execution_count) == (
        1,
        2,
        3,
    )
    assert _texts(two) == "42\n" and "ZeroDivisionError" in _texts(three)
    assert four.execution_count is None and four.outputs == []  # not reached
    assert empty.execution_count is None  # an empty cell is skipped
    assert seen.index("starting") < seen.index("busy") and seen[-1] == "idle"
    assert runtime.dirty  # outputs changed: there is something to save

    await _run(runtime, four)  # the kernel is still usable
    assert _texts(four) == "never\n" and four.execution_count == 4


@pytest.mark.anyio
async def test_read_returns_the_saved_report_with_exact_types(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    runtime = _runtime(
        {"kind": "report", "definition_id": ids["report"]},
        "t = dbv.read()\n"
        "print(len(t), t.key_fields, t.scope, t.preview, t.keys)\n"
        "print(type(t.rows[0]['salary']).__name__, sum(t['salary']), t.rows[0]['hired'])\n"
        "print([(f.name, f.type, f.key) for f in dbv.fields()][:3])\n"
        "t",
    )
    (cell,) = runtime.notebook.cells
    await _run(runtime)

    assert runtime.state == "idle", runtime.problem
    lines = _texts(cell).splitlines()
    assert lines[0] == "2 ['id'] all False ['[1]', '[2]']"
    assert lines[1] == "Decimal 30.75 2024-01-02"
    assert lines[2].startswith("[('id', 'integer', True), ('name', 'text', False)")
    table = cell.outputs[-1]["data"][TABLE_MIME]
    assert table["total"] == 2 and table["fields"][:2] == ["id", "name"]
    assert "Report “Emp report” · All filtered rows · 2 rows" in runtime.input_text
    # The kernel got rows, never the connection: no password, no file path.
    (session,) = live.live_sessions()
    assert session.identity == ""


@pytest.mark.anyio
async def test_a_notebook_without_input_or_with_a_lost_one_says_so(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    nothing = _runtime(None, "dbv.read()")
    await _run(nothing)
    assert "has no input yet" in _texts(nothing.notebook.cells[0])

    app_state.get_state().store.delete_definition(ids["custom"])
    lost = _runtime({"kind": "report", "definition_id": ids["custom"]}, "dbv.read()")
    await _run(lost)
    assert "no longer exists" in _texts(lost.notebook.cells[0])
    assert "no longer exists" in lost.input_text


@pytest.mark.anyio
async def test_a_changed_input_marks_the_cells_that_read_it_stale(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    runtime = _runtime(
        {"kind": "sheet", "definition_id": ids["sheet"]},
        "rows = dbv.read()\nprint(sum(rows['salary']), rows.revision)",
        "print('no data here')",
        "print(len(dbv.read()))",
    )
    reader, plain, reactive = runtime.notebook.cells
    reactive.reactive = True
    await _run(runtime, reader, plain)
    assert _texts(reader) == "30.75 1\n"
    assert not runtime.is_stale(reader.id) and not runtime.is_stale(plain.id)

    # A reread that finds the same rows changes nothing.
    (session,) = live.live_sessions()
    await session.refresh()
    assert not runtime.is_stale(reader.id)

    con = sqlite3.connect(user_data / "shop.db")
    con.execute("update employee set salary = 11.5 where id = 1")
    con.commit()
    con.close()
    await session.refresh()

    assert runtime.is_stale(reader.id) and not runtime.is_stale(plain.id)
    assert _texts(reader) == "30.75 1\n"  # the old output stays, marked stale
    # The reactive cell was never run by the author in this kernel: it is not run.
    await asyncio.sleep(0.3)
    assert reactive.execution_count is None

    await _run(runtime, reader, reactive)
    assert _texts(reader) == "31.75 2\n" and not runtime.is_stale(reader.id)
    assert _texts(reactive) == "2\n"

    # Now that the author ran it, the reactive cell follows the next change.
    count = reactive.execution_count
    con = sqlite3.connect(user_data / "shop.db")
    con.execute(
        "insert into employee(id, name, department_id, salary) values (3,'Cy',1,1)"
    )
    con.commit()
    con.close()
    await session.refresh()
    await _until(lambda: _texts(reactive) == "3\n" and runtime.state == "idle")
    assert reactive.execution_count == count + 1
    assert runtime.is_stale(reader.id)  # the other cell waits for its author


def _values_rows(*values: int) -> Rows:
    return Rows(
        ["id", "value"], [{"id": i, "value": v} for i, v in enumerate(values, 1)]
    )


@pytest.mark.anyio
async def test_the_rows_and_the_revision_of_a_read_belong_to_one_result(
    app_loop, user_data, monkeypatch
) -> None:
    """Review of 427e9ed, point 1: the value goes from 10 to 99 during a read."""
    _seed(user_data)
    source = ScriptedSource(_values_rows(10), _values_rows(99))
    session = AnalysisSession(source, AnalysisSpec(name="Live"))
    await session.refresh()
    runtime = _runtime(None, "dbv.read()", session=session)
    (cell,) = runtime.notebook.cells
    run = _Run("run-1", cell.id)
    runtime._current = run

    # The first read is suspended while its rows are prepared for the kernel.
    entered, release = threading.Event(), threading.Event()
    original = wire.encode_rows

    def held(fields, rows):
        if not entered.is_set():
            entered.set()
            release.wait(10)
        return original(fields, rows)

    monkeypatch.setattr(wire, "encode_rows", held)
    reading = asyncio.create_task(runtime._read(run, None))
    assert await asyncio.to_thread(entered.wait, 10)
    await session.refresh()  # meanwhile the value becomes 99
    assert session.snapshot.revision.rows[0]["value"] == 99
    release.set()
    reply = await reading

    assert wire.decode_rows(reply["fields"], reply["rows"]) == [{"id": 1, "value": 10}]
    # The number is the one of the rows that were read, not of what came later...
    assert reply["revision"] == 1
    # ...and the cell that read 10 knows that 99 has arrived.
    assert runtime.is_stale(cell.id)

    again = await runtime._read(run, None)
    assert wire.decode_rows(again["fields"], again["rows"]) == [{"id": 1, "value": 99}]
    assert again["revision"] == 2 and not runtime.is_stale(cell.id)
    # Reading the same rows once more is the same result.
    assert (await runtime._read(run, None))["revision"] == 2


@pytest.mark.anyio
async def test_a_cell_is_stale_when_the_rows_it_read_change_whatever_the_analysis_shows(
    app_loop, user_data
) -> None:
    """Review of 427e9ed, point 1: the analysis shows the selection, a cell reads all."""
    _seed(user_data)
    source = ScriptedSource(
        _values_rows(10, 20, 30),
        _values_rows(10, 20, 31),  # a row outside the selection changes
        _values_rows(11, 20, 31),  # then the selected row
    )
    source.view = ViewState(selected_keys=frozenset({"[1]"}))
    # Each explicit refresh advances the scripted data by one revision.
    session = AnalysisSession(
        source, AnalysisSpec(name="Live", scope="selected", refresh_seconds=0)
    )
    await session.refresh()
    assert [r["value"] for r in session.snapshot.revision.rows] == [10]
    runtime = _runtime(
        None,
        "print('all', sum(r['value'] for r in dbv.read('all')))",
        "t = dbv.read()\nprint(t.scope, [r['value'] for r in t])",
        "print('auto', sum(r['value'] for r in dbv.read('all')))",
        "print('no data')",
        session=session,
    )
    whole, chosen, auto, plain = runtime.notebook.cells
    auto.reactive = True
    await _run(runtime)
    assert _texts(whole) == "all 60\n" and _texts(chosen) == "selected [10]\n"
    assert not any(runtime.is_stale(c.id) for c in runtime.notebook.cells)

    await session.refresh()  # 30 -> 31: not in the selection the analysis shows
    assert [r["value"] for r in session.snapshot.revision.rows] == [10]
    assert runtime.is_stale(whole.id)  # it read all rows, and one changed
    assert not runtime.is_stale(chosen.id)  # the rows it read are the same
    assert not runtime.is_stale(plain.id)
    # The cell set to rerun follows by itself; the other waits for its author.
    await _until(lambda: _texts(auto) == "auto 61\n" and runtime.state == "idle")
    assert _texts(whole) == "all 60\n" and not runtime.is_stale(auto.id)

    await session.refresh()  # 10 -> 11: the selected row
    assert runtime.is_stale(chosen.id) and runtime.is_stale(whole.id)
    await _until(lambda: _texts(auto) == "auto 62\n" and runtime.state == "idle")
    await _run(runtime, whole, chosen)
    assert _texts(whole) == "all 62\n" and _texts(chosen) == "selected [11]\n"
    assert not any(runtime.is_stale(c.id) for c in runtime.notebook.cells)

    # The scope of the analysis changes: a cell that read "the analysis" is
    # stale, a cell that asked for all rows by name is not.
    session.analysis.scope = "all"
    await session.touch()
    assert runtime.is_stale(chosen.id) and not runtime.is_stale(whole.id)


@pytest.mark.anyio
async def test_a_live_analysis_is_the_input_and_carries_its_scope(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    source = open_saved_source(
        app_state.get_state(), {"kind": "report", "definition_id": ids["report"]}
    )
    source.search = "bob"  # the user's search in the open report
    session = AnalysisSession(source, AnalysisSpec(name="Live"))
    await session.refresh()

    runtime = _runtime(
        None, "t = dbv.read()\nprint([r['name'] for r in t], t.scope)", session=session
    )
    assert runtime.notebook.source == {"kind": "report", "definition_id": ids["report"]}
    assert "(live analysis)" in runtime.input_text
    await _run(runtime)
    assert _texts(runtime.notebook.cells[0]) == "['Bob'] all\n"

    # The editor closes: the notebook goes on with the saved report.
    session.end()
    assert "(live analysis)" not in runtime.input_text
    await _run(runtime)
    assert _texts(runtime.notebook.cells[0]) == "['Ann', 'Bob'] all\n"


@pytest.mark.anyio
async def test_publish_keeps_one_result_per_name_and_draws_it(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    runtime = _runtime(
        {"kind": "report", "definition_id": ids["report"]},
        "t = dbv.read()\n"
        "dbv.publish('Pay', t, x='name', y='salary', kind='column')\n"
        "dbv.publish('Pay', t.where(lambda r: r['id'] == 2), x='name', y='salary', kind='column')",
    )
    (cell,) = runtime.notebook.cells
    await _run(runtime)

    published = [
        o["data"][PUBLISHED_MIME]
        for o in cell.outputs
        if PUBLISHED_MIME in o.get("data", {})
    ]
    assert len(published) == 1  # the second publish replaced the first
    assert published[0]["total"] == 1 and published[0]["kind"] == "column"
    plot = published_plot(published[0])
    assert plot is not None and [(p["x"], p["y"]) for p in plot.table] == [
        ("Bob", 20.25)
    ]
    assert plot.option["series"][0]["type"] == "bar"
    for language in i18n.LANGUAGES:
        source = i18n.catalog(language)["notebook_runtime.published"].format(name="Pay")
        assert source in i18n.render_value(plot.context[0], language)

    # Saved, reopened and exported, the result is still data that draws the chart.
    again = from_ipynb(to_ipynb(runtime.notebook))
    stored = next(
        o for o in again.cells[0].outputs if PUBLISHED_MIME in o.get("data", {})
    )
    redrawn = published_plot(stored["data"][PUBLISHED_MIME])
    assert [(p["x"], p["y"]) for p in redrawn.table] == [("Bob", 20.25)]


@pytest.mark.anyio
async def test_apply_waits_for_review_and_writes_only_on_confirmation(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    code = (
        "print(dbv.apply([{'id': 2, 'name': 'Support'}, {'id': 3, 'name': 'Lab'}],"
        " table='department', key='id'))"
    )
    runtime = _runtime({"kind": "sheet", "definition_id": ids["sheet"]}, code)
    (cell,) = runtime.notebook.cells
    await _run(runtime)

    assert "Waiting for your review" in _texts(cell)
    assert "1 row to add, 1 row to change" in _texts(cell)
    assert _departments(user_data) == [(1, "Sales"), (2, "Service")]  # not written
    (proposal,) = runtime.proposals

    runtime.discard(proposal.id)
    assert runtime.proposals == [] and _departments(user_data)[1] == (2, "Service")
    assert await runtime.write(proposal.id) == (
        "This proposal is no longer available. Run the cell again."
    )

    await _run(runtime)
    (proposal,) = runtime.proposals
    assert await runtime.write(proposal.id) is None
    assert _departments(user_data) == [(1, "Sales"), (2, "Support"), (3, "Lab")]
    assert runtime.proposals == []

    await _run(runtime)  # the same rows again: nothing left to do
    assert "Nothing to write" in _texts(cell) and runtime.proposals == []

    bad = _runtime(
        {"kind": "sheet", "definition_id": ids["sheet"]},
        "dbv.apply([{'name': 'x'}], table='department', key='name')",
    )
    await _run(bad)
    assert "must be the primary key" in _texts(bad.notebook.cells[0])


@pytest.mark.anyio
async def test_interrupt_restart_and_late_results(app_loop, user_data) -> None:
    _seed(user_data)
    runtime = _runtime(
        None,
        "kept = 1",
        "import time\nprint('start')\ntime.sleep(60)",
        "print('queued')",
    )
    first, slow, queued = runtime.notebook.cells
    await _run(runtime, first)

    await runtime.run_cells([slow.id, queued.id])
    await _until(lambda: "start" in _texts(slow))
    assert runtime.state == "busy" and runtime.is_queued(queued.id)
    runtime.interrupt()
    await _until(lambda: runtime.state == "idle")
    assert "KeyboardInterrupt" in _texts(slow)
    assert queued.outputs == [] and not runtime.is_queued(queued.id)

    # Restart while a cell runs: its late output is dropped, variables are gone.
    await runtime.run_cells([slow.id])
    await _until(lambda: "start" in _texts(slow))
    old = runtime._client
    await runtime.restart()
    assert runtime.state == "idle" and runtime._client is not old and not old.alive
    runtime._handle(
        {"op": "stream", "run": "an-old-run", "name": "stdout", "text": "late"}
    )
    assert "late" not in _texts(slow)
    probe = Cell(source="kept")
    runtime.notebook.cells.append(probe)
    await _run(runtime, probe)
    assert "NameError" in _texts(probe)


@pytest.mark.anyio
async def test_a_dead_kernel_is_shown_and_closing_removes_the_process(
    app_loop, user_data
) -> None:
    _seed(user_data)
    runtime = _runtime(None, "import os\nos._exit(3)", "print('after')")
    crash, after = runtime.notebook.cells
    await runtime.run_cells([crash.id, after.id])
    await _until(lambda: runtime.state == "dead")

    assert "KernelStopped" in _texts(crash) and "exit code 3" in runtime.problem
    assert after.outputs == [] and not runtime.is_queued(after.id)

    await _run(runtime, after)  # Run starts a new kernel
    assert _texts(after) == "after\n"
    process = runtime._client._process
    runtime.close()
    assert process.poll() is not None and runtime.closed
    runtime.close()  # closing twice is harmless


@pytest.mark.anyio
async def test_a_change_of_identity_ends_the_kernel_and_blocks_writes(
    app_loop, user_data
) -> None:
    ids = _seed(user_data)
    runtime = _runtime(
        {"kind": "sheet", "definition_id": ids["sheet"]},
        "dbv.apply([{'id': 3, 'name': 'Lab'}], table='department', key='id')",
    )
    await _run(runtime)
    (proposal,) = runtime.proposals
    process = runtime._client._process

    set_identity("someone.else@example.org")

    assert process.poll() is not None and runtime.state == "dead"
    assert "identity changed" in runtime.problem and runtime.proposals == []
    assert await runtime.write(proposal.id) is not None
    assert _departments(user_data) == [(1, "Sales"), (2, "Service")]
    assert [Decimal("1.5")] == [Decimal("1.5")]
