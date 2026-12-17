"""The notebook pages with NiceGUI's simulated user and a real kernel (LA-13)."""

# ruff: noqa: F811 - the imported fixtures are requested by parameter name
from __future__ import annotations

import asyncio
import json

import pytest

from dbvisual.app.analysis import session as live
from dbvisual.app.notebook_runtime import _runtimes, close_all
from dbvisual.app.notebook_store import (
    create_notebook,
    list_notebooks,
    load_notebook,
    notebook_url,
    save_notebook,
)
from dbvisual.notebook.document import PUBLISHED_MIME, Cell, Notebook
from tests.test_ui_pages import _seed, user, user_data  # noqa: F401


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture(autouse=True)
def nothing_left_running():
    yield
    close_all()
    live.end_all("The test ended.")


async def _until(condition, seconds: float = 30.0) -> None:
    for _ in range(int(seconds / 0.05)):
        if condition():
            return
        await asyncio.sleep(0.05)
    assert condition()


def _runtime():
    (runtime,) = _runtimes
    return runtime


@pytest.mark.anyio
async def test_the_list_creates_and_deletes_notebooks(user, user_data) -> None:
    _seed(user_data)
    await user.open("/notebooks")
    await user.should_see("No notebooks yet.")
    await user.should_see("DBVisual copies it without running any cells.")

    user.find("New notebook").click()
    await user.should_see("Notebook name")
    user.find("Notebook name").type("../bad")
    user.find("Save").click()
    await user.should_see("A notebook name starts with a letter or digit")
    assert list_notebooks() == []

    create_notebook("Levels")
    await user.open("/notebooks")
    await user.should_see("Levels")
    user.find(marker="open-notebook").click()
    # NiceGUI's simulated user does not load embedded browsing contexts.
    # Assert the real tab target, then let the same user open its document.
    await user.should_see(marker="workspace-document")
    frame = next(iter(user.find(marker="workspace-document").elements))
    assert frame.props["src"].startswith(notebook_url("Levels") + "?workspace=")
    await user.open(frame.props["src"])
    await user.should_see("Kernel: not started")


@pytest.mark.anyio
async def test_opening_a_notebook_shows_saved_outputs_and_runs_nothing(
    user, user_data
) -> None:
    ids = _seed(user_data)
    saved = Notebook(
        source={"kind": "report", "definition_id": ids["report"]},
        cells=[
            Cell(kind="markdown", source="# Pay check\n<script>alert(1)</script>"),
            Cell(
                source="print('ran')",
                execution_count=4,
                outputs=[
                    {"output_type": "stream", "name": "stdout", "text": "saved text\n"},
                    {
                        "output_type": "error",
                        "ename": "ValueError",
                        "evalue": "bad",
                        "traceback": ["\x1b[31mValueError\x1b[0m: bad"],
                    },
                ],
            ),
        ],
    )
    save_notebook("Pay", saved)

    await user.open(notebook_url("Pay"))
    await user.should_see("Kernel: not started")
    await user.should_see("saved text")
    await user.should_see("ValueError: bad")  # colour codes are not shown
    await user.should_see("[4]")
    await user.should_see("Report “Emp report” (read when a cell asks)")
    await asyncio.sleep(0.5)

    runtime = _runtime()
    assert runtime.state == "stopped" and runtime._client is None
    assert live.live_sessions() == [] and not runtime.dirty
    assert load_notebook("Pay").cells[1].execution_count == 4  # file untouched

    await user.open("/notebooks/No such notebook")
    await user.should_see("There is no notebook named “No such notebook”.")


@pytest.mark.anyio
async def test_run_all_shows_outputs_tables_and_a_published_chart(
    user, user_data
) -> None:
    ids = _seed(user_data)
    code = (
        "t = dbv.read()\n"
        "print('rows:', len(t))\n"
        "dbv.publish('Pay by person', t, x='name', y='salary', kind='column')\n"
        "t"
    )
    save_notebook(
        "Pay",
        Notebook(
            source={"kind": "report", "definition_id": ids["report"]},
            cells=[Cell(source=code), Cell(source="1 / 0"), Cell(source="print('no')")],
        ),
    )
    await user.open(notebook_url("Pay"))
    user.find("Run all").click()
    runtime = _runtime()
    await _until(lambda: runtime.state == "idle" and not runtime.running_cell)

    await user.should_see("Kernel: idle")
    await user.should_see("rows: 2")
    await user.should_see("Published: Pay by person")
    await user.should_see("ZeroDivisionError")
    await user.should_not_see("no\n")
    first, failed, skipped = runtime.notebook.cells
    assert (first.execution_count, failed.execution_count) == (1, 2)
    assert skipped.execution_count is None  # Run all stopped at the error
    assert any(PUBLISHED_MIME in o.get("data", {}) for o in first.outputs)
    await user.should_see("Report “Emp report” · All filtered rows · 2 rows")

    # Save keeps the outputs; the file is a Jupyter notebook.
    assert runtime.dirty
    user.find("Save").click()
    await user.should_see("Notebook saved.")
    stored = json.loads((user_data / "notebooks" / "Pay.ipynb").read_text("utf-8"))
    assert stored["nbformat"] == 4 and stored["cells"][0]["execution_count"] == 1
    assert not runtime.dirty

    # Leaving the page ends the kernel process.
    process = runtime._client._process
    page = user.client
    await user.open("/notebooks")
    page.delete()
    assert process.poll() is not None and runtime.closed


@pytest.mark.anyio
async def test_a_proposed_write_is_reviewed_on_the_page(user, user_data) -> None:
    import sqlite3

    ids = _seed(user_data)
    code = (
        "dbv.apply([{'id': 2, 'name': 'Support'}, {'id': 3, 'name': 'Lab'}],"
        " table='department', key='id')"
    )
    save_notebook(
        "Write",
        Notebook(
            source={"kind": "sheet", "definition_id": ids["sheet"]},
            cells=[Cell(source=code)],
        ),
    )

    def departments() -> list[tuple]:
        con = sqlite3.connect(user_data / "shop.db")
        try:
            return con.execute("select id, name from department order by id").fetchall()
        finally:
            con.close()

    await user.open(notebook_url("Write"))
    user.find("Run all").click()
    runtime = _runtime()
    await _until(lambda: runtime.state == "idle" and runtime.proposals)

    await user.should_see("Review write to “department”")
    await user.should_see("1 row to add, 1 row to change, 0 already stored")
    await user.should_see("Nothing has been written yet.")
    # The stored value is listed beside the new one.
    (proposal,) = runtime.proposals
    change = next(c for c in proposal.changes if c.kind == "update")
    assert (change.before, change.values) == ({"name": "Service"}, {"name": "Support"})
    assert departments() == [(1, "Sales"), (2, "Service")]

    user.find("Write to database").click()
    await user.should_see("Written to “department”: 1 added, 1 changed.")
    assert departments() == [(1, "Sales"), (2, "Support"), (3, "Lab")]
    await user.should_not_see("Review write to “department”", retries=1)


@pytest.mark.anyio
async def test_double_submit_and_discard_during_input_lookup(monkeypatch) -> None:
    from types import SimpleNamespace

    from dbvisual.app import notebook_runtime as rt

    monkeypatch.setattr(rt, "get_identity", lambda: "user")
    runtime = rt.NotebookRuntime(None, "Review", Notebook(cells=[Cell()]))
    first, second = SimpleNamespace(id="first"), SimpleNamespace(id="second")
    runtime.proposals = [first, second]
    started, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def source():
        started.set()
        await resume.wait()
        return SimpleNamespace(source=SimpleNamespace(engine=None))

    async def write(function, engine, item):
        assert function == rt.commit
        calls.append(item.id)

    monkeypatch.setattr(runtime, "_input", source)
    monkeypatch.setattr(rt, "run", SimpleNamespace(io_bound=write))
    task = asyncio.create_task(runtime.write("first"))
    await asyncio.wait_for(started.wait(), timeout=3)
    assert await runtime.write("first")
    resume.set()
    assert await task is None
    assert calls == ["first"]
    started.clear()
    resume.clear()
    task = asyncio.create_task(runtime.write("second"))
    await asyncio.wait_for(started.wait(), timeout=3)
    runtime.discard("second")
    resume.set()
    assert await task
    assert calls == ["first"]
    assert not runtime.proposals


@pytest.mark.anyio
async def test_analyze_offers_open_in_notebook_on_the_live_rows(
    user, user_data
) -> None:
    ids = _seed(user_data)
    await user.open(f"/reports/{ids['report']}")
    await user.should_see("2 rows loaded.")
    user.find("Analyze").click()
    await user.should_see("All filtered rows · 2 rows")
    await user.should_see("Open in notebook")
    (session,) = live.live_sessions()

    # The notebook page bound to that analysis reads its rows as they are shown.
    create_notebook("Live", {"kind": "report", "definition_id": ids["report"]})
    notebook = load_notebook("Live")
    notebook.cells[0].source = "print([r['name'] for r in dbv.read()])"
    save_notebook("Live", notebook)
    session.source.search = "ann"
    await session.touch()

    await user.open(notebook_url("Live", session.id))
    await user.should_see(
        "Report “Emp report” (live analysis) · All filtered rows · 1 row"
    )
    user.find("Run all").click()
    runtime = next(r for r in _runtimes if r.name == "Live")
    await _until(lambda: runtime.state == "idle" and not runtime.running_cell)
    await user.should_see("['Ann']")
