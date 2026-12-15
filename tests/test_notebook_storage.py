"""Cross-engine checks using the installed sales dataset and a second file."""

# ruff: noqa: F811, F401
import sqlite3

import pytest

from dbvisual.app.notebook_runtime import open_runtime
from dbvisual.app.notebook_store import (
    load_notebook,
    save_notebook,
    save_draft,
    recover_draft,
    list_notebooks,
)
from dbvisual.app.open_database import open_local
from dbvisual.app.publications import reference, resolve
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.state import get_state
from dbvisual.notebook.document import Cell, Notebook, NotebookError, PUBLISHED_MIME
from tests.test_demo import installed, user_data
from tests.test_notebook_app import _run, _texts, anyio_backend, app_loop


def test_recover_source_only_and_reject_concurrent_overwrite(installed, user_data):
    book = Notebook(cells=[Cell(source="price = 8")])
    save_notebook("Estimate", book)
    book.cells[0].source = "price = 9"
    book.cells[0].outputs = [dict(output_type="stream", name="stdout", text="old")]
    save_draft("Estimate", book)
    saved = load_notebook("Estimate")
    assert saved.cells[0].source == "price = 8"
    draft = recover_draft("Estimate", saved)
    assert draft[0].source == "price = 9" and draft[0].outputs == []
    assert [i.name for i in list_notebooks() if i.name.startswith("Estimate")] == [
        "Estimate"
    ]
    a = open_runtime(get_state(), "Estimate", book)
    b = open_runtime(get_state(), "Estimate", saved)
    try:
        a.save()
        assert recover_draft("Estimate", saved) is None
        with pytest.raises(NotebookError):
            b.save()
        assert load_notebook("Estimate").cells[0].source == "price = 9"
    finally:
        a.close()
        b.close()


@pytest.mark.anyio
@pytest.mark.parametrize("dialect", ["sqlite", "duckdb"])
async def test_sales_reopen_edit_and_recalculate(
    dialect, installed, user_data, app_loop
):
    state = get_state()
    with sqlite3.connect(installed.path) as original:
        rows = original.execute(
            "select sale_id,quantity,unit_price_eur,production_unit_cost_eur from sale"
        ).fetchall()
    path = user_data / ("analysis." + dialect)
    connect = (
        sqlite3.connect
        if dialect == "sqlite"
        else pytest.importorskip("duckdb").connect
    )
    db = connect(str(path))
    db.execute(
        "create table line_item (id integer primary key, qty integer, price real, cost real)"
    )
    db.executemany("insert into line_item values (?,?,?,?)", rows)
    db.commit()
    sql = "select sum(qty * (price-cost)) from line_item"
    expected = db.execute(sql).fetchone()[0]
    db.close()
    cid = open_local(state, str(path), dialect=dialect)
    report = ReportSpec(
        connection_id=cid,
        source="custom",
        custom_sql="select * from line_item order by id",
        key_fields=["id"],
    )
    app_id = state.store.get_definition(installed.definitions["op_sheet"])["app_id"]
    did = state.store.create_definition_in(app_id, "report", "Items", report.to_json())
    book = Notebook(
        source=dict(kind="report", definition_id=did),
        cells=[
            Cell(source="items=dbv.read()"),
            Cell(
                source='dbv.publish_scalar("net",sum(r["qty"]*(r["price"]-r["cost"]) for r in items),"EUR")'
            ),
        ],
    )
    runtime = open_runtime(state, "Items", book)
    await _run(runtime)
    assert all(c.execution["state"] == "ok" for c in book.cells), [
        _texts(c) for c in book.cells
    ]
    runtime.save()
    runtime.close()
    book = load_notebook("Items")
    last = book.cells[-1]
    ref = reference(book, last, last.outputs[-1]["data"][PUBLISHED_MIME])
    assert float(resolve(ref, cid).rows[0]["value"]) == pytest.approx(expected)
    from dbvisual.app.sheet_service import resolve_saved_engine

    engine, _ = resolve_saved_engine(state.store.get_connection(cid), state.secrets)
    with engine.begin() as writer:
        writer.exec_driver_sql("update line_item set cost=cost+1")
        changed = writer.exec_driver_sql(sql).scalar_one()
    assert expected != changed
    with pytest.raises(ValueError):
        resolve(ref, cid)
    reopened = open_runtime(state, "Items", book)
    assert reopened.state == "stopped"
    await _run(reopened)
    reopened.save()
    reopened.close()
    assert float(resolve(ref, cid).rows[0]["value"]) == pytest.approx(changed)


@pytest.mark.anyio
@pytest.mark.parametrize("key", ["riverbero", "tonale"])
async def test_acoustic_tab_formula_cells_round_trip(
    key, user_data, installed, app_loop
):
    from dbvisual.demo.workbook_samples import open_workbook
    from editions.acustica.workbook_ui import tab_definition

    state = get_state()
    _, ids, engine, _ = open_workbook(key, state, user_data)
    anchor = next(iter(ids.values()))
    with engine.connect() as db:
        sheet = db.exec_driver_sql(
            f"select sheet from {key}_workbook_cells where formula is not null order by sheet limit 1"
        ).scalar_one()
        expected = db.exec_driver_sql(
            f"select count(*), count(formula) from {key}_workbook_cells where sheet=?",
            (sheet,),
        ).one()
    did = tab_definition(state, anchor, key + "_", sheet)
    assert tab_definition(state, anchor, key + "_", sheet) == did
    book = Notebook(
        source={"kind": "report", "definition_id": did},
        cells=[
            Cell(source="rows=dbv.read()"),
            Cell(
                source='dbv.publish("cells",[{"n":len(rows),"formulas":sum(r["formula"] is not None for r in rows)}])'
            ),
        ],
    )
    runtime = open_runtime(state, "Cells", book)
    await _run(runtime)
    assert all(c.execution["state"] == "ok" for c in book.cells), [
        _texts(c) for c in book.cells
    ]
    runtime.save()
    runtime.close()
    saved = load_notebook("Cells")
    c = saved.cells[-1]
    ref = reference(saved, c, c.outputs[-1]["data"][PUBLISHED_MIME])
    from dbvisual.app.catalog import binding

    cid = binding(state.store.get_definition(did))["connection_id"]
    assert resolve(ref, cid).rows == [{"n": expected[0], "formulas": expected[1]}]


def test_change_between_loading_and_opening_editor_is_not_overwritten(installed):
    initial = Notebook(cells=[Cell(source="price = 8")])
    save_notebook("Estimate", initial)
    stale = load_notebook("Estimate")
    initial.cells[0].source = "price = 9"
    save_notebook("Estimate", initial)
    runtime = open_runtime(get_state(), "Estimate", stale)
    try:
        runtime.touch()
        with pytest.raises(NotebookError):
            runtime.save()
        assert runtime.dirty
        assert load_notebook("Estimate").cells[0].source == "price = 9"
    finally:
        runtime.close()


def test_direct_save_detects_external_edit_even_with_same_file_attributes(tmp_path):
    import os
    book = Notebook(cells=[Cell(source="value = 1")])
    path = save_notebook("Sensor", book, tmp_path)
    stat = path.stat()
    data = path.read_bytes().replace(b"value = 1", b"value = 2")
    path.write_bytes(data)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    book.cells[0].source = "value = 3"
    with pytest.raises(NotebookError):
        save_notebook("Sensor", book, tmp_path)
    assert path.read_bytes() == data


def test_concurrent_direct_saves_serialize_and_cannot_recreate_deleted_file(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from dbvisual.app.notebook_store import delete_notebook

    save_notebook("Trials", Notebook(cells=[Cell(source="n = 0")]), tmp_path)
    barrier = Barrier(2)

    def save(n):
        loaded = load_notebook("Trials", tmp_path)
        loaded.cells[0].source = f"n = {n}"
        barrier.wait(5)
        try:
            save_notebook("Trials", loaded, tmp_path)
        except NotebookError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(save, [1, 2])) == [False, True]
    last = load_notebook("Trials", tmp_path)
    delete_notebook("Trials", tmp_path)
    with pytest.raises(NotebookError):
        save_notebook("Trials", last, tmp_path)
    assert not list_notebooks(tmp_path)
