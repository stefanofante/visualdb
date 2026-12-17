"""Editor reads and writes leave the event loop while controls stay disabled."""

import asyncio
import sys
import threading

import pytest
from nicegui import ui

from tests.test_ui_pages import _seed, user, user_data  # noqa: F401


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["sheet", "form", "master_detail"])
async def test_editor_page_reads_use_worker_threads(user, user_data, monkeypatch, kind):
    ids = _seed(user_data)
    event_thread = threading.get_ident()
    calls = []
    module = (
        sys.modules["dbvisual.app.pages.master_detail"]
        if kind == "master_detail"
        else sys.modules["dbvisual.app.components.editor_query"]
    )
    for name in (
        ["fetch_page", "count_rows", "load_details"]
        if kind == "master_detail"
        else ["fetch_page"]
    ):
        original = getattr(module, name)

        def checked(*args, original=original, name=name, **kwargs):
            calls.append((name, threading.get_ident()))
            return original(*args, **kwargs)

        monkeypatch.setattr(module, name, checked)
    route = "master-detail" if kind == "master_detail" else kind + "s"
    await user.open(f"/{route}/{ids[kind]}")
    await user.should_see(
        {"sheet": "Page 1", "form": "Record 1", "master_detail": "Master 1"}[kind]
    )
    assert calls
    assert all(thread != event_thread for _, thread in calls)


@pytest.mark.anyio
@pytest.mark.parametrize("kind", ["sheet", "form", "master_detail"])
async def test_editor_saves_use_workers_and_disable_controls(
    user, user_data, monkeypatch, kind
):
    ids = _seed(user_data)
    event_thread = threading.get_ident()
    module_name = {
        "sheet": "sheets",
        "form": "forms",
        "master_detail": "master_detail",
    }[kind]
    module = sys.modules[f"dbvisual.app.pages.{module_name}"]
    function = "execute_save" if kind == "master_detail" else "save_reviewed"
    original = getattr(module, function)
    observations = []
    completed = threading.Event()

    def checked(*args, **kwargs):
        elements = list(user.client.elements.values())
        buttons = [
            e
            for e in elements
            if isinstance(e, ui.button)
            and e.props.get("label") in ("Save", "Save all", "Save changes")
        ]
        observations.append(
            (threading.get_ident(), [button.enabled for button in buttons])
        )
        try:
            return original(*args, **kwargs)
        finally:
            completed.set()

    monkeypatch.setattr(module, function, checked)
    route = "master-detail" if kind == "master_detail" else kind + "s"
    await user.open(f"/{route}/{ids[kind]}")
    await user.should_see({"sheet": "Page 1", "form": "Record 1",
                           "master_detail": "Master 1"}[kind], retries=60)
    if kind == "sheet":
        grid = next(e for e in user.find(ui.aggrid).elements)
        owner = next(
            listener.handler.__self__
            for listener in grid._event_listeners.values()
            if getattr(listener.handler, "__name__", "") == "_on_cell_changed"
        )
        row = owner.rows[0]
        row["name"] = "Changed"
        owner._dirty_ids.add(row[owner._ID])
    else:
        name = next(
            e for e in user.find(ui.input).elements if e.props.get("label") == "name"
        )
        name.value = "Changed"
    user.find(
        kind=ui.button, content="Save all" if kind == "master_detail" else "Save"
    ).click()
    if kind != "master_detail":
        await user.should_see("Review pending changes")
        user.find(kind=ui.button, content="Save changes").click()
    for _ in range(60):
        if completed.is_set():
            break
        await asyncio.sleep(0.05)
    assert completed.is_set()
    assert observations
    assert all(
        thread != event_thread and enabled and not any(enabled)
        for thread, enabled in observations
    )
    await user.should_see(
        "Master record and details saved." if kind == "master_detail" else "Changes saved.",
        retries=60,
    )
