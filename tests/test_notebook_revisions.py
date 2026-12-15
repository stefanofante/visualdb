"""Execution order, cell lifetime and saved publication contracts with a real kernel."""
# ruff: noqa: F811, F401

import pytest

from dbvisual.app.ai.conversation import fingerprint
from dbvisual.app.mcp_access import Grant, Registry, Denied
from dbvisual.app.mcp_tools import Gateway, catalog
from dbvisual.app.notebook_runtime import open_runtime
from dbvisual.app.notebook_store import load_notebook, save_notebook
from dbvisual.app.publications import reference, resolve
from dbvisual.app.state import get_state
from dbvisual.demo.sales import DISCOUNT_NOTEBOOK
from dbvisual.notebook.document import PUBLISHED_MIME
from dbvisual.notebook.wire import decode_rows
from tests.test_demo import installed, user_data  # noqa: F401
from tests.test_notebook_app import (
    _runtime,
    _run,
    _texts,
    _until,
    anyio_backend,
    app_loop,
)  # noqa: F401

pytestmark = pytest.mark.anyio


def runtime_for(demo, *src):
    return _runtime(
        {"kind": "sheet", "definition_id": demo.definitions["op_sheet"]}, *src
    )


def results(cell):
    return [
        o["data"][PUBLISHED_MIME]
        for o in cell.outputs
        if PUBLISHED_MIME in o.get("data", {})
    ]


def discount(cell):
    payload = next(
        p for p in results(cell) if p["name"] == "Discount impact by product"
    )
    row = decode_rows(payload["fields"], payload["rows"])[0]
    return row["discounted_revenue_eur"], row["discounted_margin_eur"]


async def test_discount_skipping_calculation_cannot_relabel_old_rows(
    installed, app_loop
):
    book = load_notebook(DISCOUNT_NOTEBOOK)
    r = open_runtime(get_state(), DISCOUNT_NOTEBOOK, book)
    _, config, calc, publish = book.cells
    await _run(r)
    assert discount(publish) == (450, 150)
    config.source = config.source.replace("0.10", "0.20")
    await _run(r, config, publish)
    assert not results(publish), discount(publish)
    assert r.is_stale(calc.id)
    await _run(r)
    assert discount(publish) == (400, 100)


async def test_edited_assignment_blocks_stale_variable(installed, app_loop):
    r = runtime_for(
        installed, "costo = 100", 'dbv.publish_scalar("margine", 150-costo, "EUR")'
    )
    a, b = r.notebook.cells
    await _run(r)
    assert results(b)[0]["rows"] == [[50]]
    a.source = "costo = 120"
    await _run(r, b)
    assert not results(b), results(b)[0]["rows"]
    assert r.is_stale(b.id)
    await _run(r)
    assert results(b)[0]["rows"] == [[30]]


async def test_edit_while_running_does_not_stamp_the_new_source(installed, app_loop):
    src = 'import time\nprint("ready")\ntime.sleep(.45)\ndbv.publish_scalar("v",1)'
    r = runtime_for(installed, src)
    c = r.notebook.cells[0]
    await r.run_cells([c.id])
    await _until(lambda: "ready" in _texts(c))
    c.source = 'dbv.publish_scalar("v",2)'
    await _until(lambda: r.state == "idle")
    r.save()
    assert not results(load_notebook("Test").cells[0])
    assert r.is_stale(c.id)
    await _run(r)
    assert results(c)[0]["rows"] == [[2]]


async def test_save_while_publishing_never_commits_partial_output(installed, app_loop):
    r = runtime_for(
        installed,
        'import time\ndbv.publish_scalar("early",7)\nprint("sent")\ntime.sleep(.55)\nraise RuntimeError("final error")',
    )
    c = r.notebook.cells[0]
    await r.run_cells([c.id])
    await _until(lambda: "sent" in _texts(c))
    assert r.state == "busy"
    r.save()
    disk = load_notebook("Test").cells[0]
    await _until(lambda: r.state == "idle")
    assert not results(disk), (results(disk)[0]["rows"], r.dirty)
    assert r.dirty and "final error" in _texts(c)
    assert not results(c)


def mcp_read(demo, state, base, limit=20):
    available = catalog(state, demo.connection_id, base)
    nid = next(
        k
        for k, (kind, name, _) in available.items()
        if name == "Test" and kind == "notebook"
    )
    source = available[nid][2]["source"]
    registry = Registry(base)
    grant = Grant.create(
        state.store.get_connection(demo.connection_id),
        client="Lab",
        transport="stdio",
        limit=limit,
        rights={"results", "deliver", "schema"},
        objects={k: fingerprint(available[k]) for k in (nid, source)},
    )
    key, token = registry.issue(grant)
    registry.enable("stdio", True)
    try:
        return Gateway(state, registry).execute(
            token,
            "stdio",
            "get_analysis_results",
            dict(database_id=grant.resource, object_id=nid),
        )
    finally:
        registry.revoke(key)


async def test_mcp_rejects_failed_cell_just_like_local_resolution(
    installed, app_loop, user_data
):
    r = runtime_for(installed, 'dbv.publish_scalar("measure",42)')
    await _run(r)
    r.save()
    state = get_state()
    assert mcp_read(installed, state, user_data)[0]["rows"] == [{"value": 42}]
    book = load_notebook("Test")
    cell = book.cells[0]
    ref = reference(book, cell, results(cell)[0])
    cell.outputs.append(
        dict(
            output_type="error",
            ename="RuntimeError",
            evalue="failed",
            traceback=["failed"],
        )
    )
    save_notebook("Test", book)
    with pytest.raises(ValueError):
        resolve(ref, installed.connection_id)
    with pytest.raises((ValueError, Denied)):
        mcp_read(installed, state, user_data)


async def test_deleted_running_cell_releases_the_queue(installed, app_loop):
    r = runtime_for(
        installed, 'import time\nprint("running")\ntime.sleep(.35)', 'print("next")'
    )
    a, b = r.notebook.cells
    await r.run_cells([a.id, b.id])
    await _until(lambda: "running" in _texts(a))
    r.notebook.cells.remove(a)
    await _until(lambda: r.state == "idle", seconds=3)
    assert not r.is_queued(b.id) and not r.running_cell
    await _run(r, b)
    assert "next" in _texts(b)


@pytest.mark.parametrize("count", [4999, 5000, 5001, 50000])
async def test_publication_boundaries_are_lossless(installed, app_loop, count):
    r = runtime_for(
        installed, 'dbv.publish("sample",[{"n":i} for i in range(' + str(count) + ")])"
    )
    await _run(r)
    r.save()
    book = load_notebook("Test")
    c = book.cells[0]
    payload = results(c)[0]
    assert len(payload["rows"]) == payload["total"] == count
    rows = resolve(reference(book, c, payload), installed.connection_id)
    assert not rows.truncated and rows.rows[-1]["n"] == count - 1


async def test_transitive_order_deletion_and_persisted_staleness(
    installed, app_loop, user_data
):
    r = runtime_for(installed, "x = 4", "y = x * 2", 'dbv.publish_scalar("z",y+1)')
    a, b, c = r.notebook.cells
    await _run(r)
    r.save()
    ref = reference(r.notebook, c, results(c)[0])
    assert resolve(ref, installed.connection_id).rows == [{"value": 9}]
    await _run(r, a)
    assert r.is_stale(c.id)
    r.save()
    with pytest.raises(ValueError):
        resolve(ref, installed.connection_id)
    with pytest.raises((ValueError, Denied)):
        mcp_read(installed, get_state(), user_data)
    await _run(r)
    r.notebook.cells[:] = [b, a, c]
    assert r.is_stale(c.id)
    await _run(r, c)
    assert not results(c)
    r.notebook.cells.remove(a)
    await _run(r, b)
    assert r.is_stale(b.id)
    await r.restart()
    assert not r.variables
    await _run(r, c)
    assert "NameError" in _texts(c)


async def test_save_while_running_success_and_changed_queue(installed, app_loop):
    r = runtime_for(
        installed,
        'import time\ndbv.publish_scalar("v",23)\nprint("sent")\ntime.sleep(.45)',
        "print(1)",
    )
    a, b = r.notebook.cells
    await r.run_cells([a.id, b.id])
    await _until(lambda: "sent" in _texts(a))
    b.source = "print(2)"
    r.save()
    assert not results(load_notebook("Test").cells[0])
    await _until(lambda: r.state == "idle")
    assert b.execution_count is None and not r.is_queued(b.id)
    assert r.dirty and results(a)[0]["rows"] == [[23]]
    r.save()
    assert results(load_notebook("Test").cells[0])[0]["rows"] == [[23]]


async def test_saved_source_change_blocks_use_and_rereads_on_run_all(
    installed, app_loop, user_data
):
    import sqlite3

    r = runtime_for(
        installed,
        "data=dbv.read()",
        'dbv.publish_scalar("total",sum(row["incident_mw"] or 0 for row in data))',
    )
    a, b = r.notebook.cells
    await _run(r)
    r.save()
    ref = reference(r.notebook, b, results(b)[0])
    with sqlite3.connect(installed.path) as con:
        con.execute("UPDATE op_spectrum SET incident_mw=incident_mw+2")
        expected = con.execute("SELECT SUM(incident_mw) FROM op_spectrum").fetchone()[0]
    with pytest.raises(ValueError):
        resolve(ref, installed.connection_id)
    with pytest.raises((ValueError, Denied)):
        mcp_read(installed, get_state(), user_data)
    await _run(r, b)
    assert r.is_stale(a.id) and not results(b)
    await _run(r)
    r.save()
    assert resolve(ref, installed.connection_id).rows[0]["value"] == pytest.approx(
        expected
    )


async def test_storage_and_delivery_have_separate_limits(
    installed, app_loop, user_data
):
    r = runtime_for(installed, 'dbv.publish("big",[{"v":i} for i in range(50001)])')
    c = r.notebook.cells[0]
    await _run(r)
    assert not results(c) and "50,000" in _texts(c)
    c.source = c.source.replace("50001", "5001")
    await _run(r)
    r.save()
    item = mcp_read(installed, get_state(), user_data, limit=3)[0]
    assert item["rows"] == [{"v": i} for i in range(3)]
    assert item["total"] == 5001 and item["truncated"]


async def test_interrupt_discards_staged_publication(installed, app_loop):
    r = runtime_for(
        installed,
        'dbv.publish_scalar("first",1)\nprint("sent")\nwhile True: pass',
        "print(3)",
    )
    a, b = r.notebook.cells
    await r.run_cells([a.id, b.id])
    await _until(lambda: "sent" in _texts(a))
    r.interrupt()
    await _until(lambda: r.state == "idle")
    assert not results(a) and not r.is_queued(b.id)
    assert a.execution["state"] == "interrupted"
    await _run(r, b)
    assert "3" in _texts(b)


async def test_an_inserted_assignment_cannot_be_skipped(installed, app_loop):
    from dbvisual.notebook.document import Cell

    r = runtime_for(installed, "cost=100", 'dbv.publish_scalar("net",150-cost)')
    a, b = r.notebook.cells
    await _run(r)
    r.notebook.cells.insert(1, Cell(source="cost=120"))
    assert r.is_stale(b.id)
    await _run(r, b)
    assert not results(b)
    await _run(r)
    assert results(b)[0]["rows"] == [[30]]
    await _run(r, a, b)
    assert not results(b)


async def test_mutation_makes_the_writer_a_dependency(installed, app_loop):
    r = runtime_for(
        installed,
        "amounts=[10]",
        "amounts.append(2)",
        'dbv.publish_scalar("n",sum(amounts))',
    )
    a, b, c = r.notebook.cells
    await _run(r)
    assert results(c)[0]["rows"] == [[12]]
    b.source = "amounts.append(7)"
    await _run(r, c)
    assert not results(c)
    await _run(r)
    assert results(c)[0]["rows"] == [[17]]


async def test_clearing_display_does_not_forget_live_input_revisions(installed, app_loop):
    import sqlite3

    runtime = runtime_for(
        installed,
        'data = dbv.read()',
        'dbv.publish_scalar("watts", sum(r["incident_mw"] or 0 for r in data))',
    )
    read, publish = runtime.notebook.cells
    await _run(runtime)
    runtime.clear_outputs()
    with sqlite3.connect(installed.path) as db:
        db.execute("UPDATE op_spectrum SET incident_mw = incident_mw + 1")
    await _run(runtime, publish)
    assert runtime.is_stale(read.id)
    assert not results(publish)


async def test_first_dependency_to_rerun_tracks_actual_execution(installed, app_loop):
    r = runtime_for(installed, "cost = 100", "net = 150 - cost",
                    'dbv.publish_scalar("net", net)')
    cost, calc, publish = r.notebook.cells
    await _run(r)
    assert r.first_required_cell(publish) is None
    cost.source = "cost = 120"
    assert r.first_required_cell(publish) is cost
    await _run(r, cost, publish)
    assert not results(publish)
    assert r.first_required_cell(publish) is calc
    await _run(r, calc, publish)
    assert r.first_required_cell(publish) is None
    assert results(publish)[0]["rows"] == [[30]]
