"""Read back a real notebook publication through report and form models."""

import sqlite3

import pytest

from dbvisual.app.definitions import validated_json
from dbvisual.app.notebook_store import load_notebook, rename_notebook, save_notebook
from dbvisual.app.publication_ui import dashboard, linked_report
from dbvisual.app.publications import reference, resolve, scalar_inputs
from dbvisual.app.report_service import ReportSpec, load_report
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.notebook.document import PUBLISHED_MIME
from tests.test_demo import installed, user_data  # noqa: F401
from tests.test_notebook_app import _run, _runtime, _texts, anyio_backend, app_loop  # noqa: F401


@pytest.mark.anyio
async def test_shared_measure_revision_invalidates_all_publications(installed,app_loop):  # noqa: F811
    from dbvisual.app import measures as ms
    from dbvisual.app.components.measures import source_id
    from dbvisual.app.components.reconciliation import read_source
    from dbvisual.app.publications import table_outputs
    from dbvisual.core.rowstream import CancelToken

    state=get_state()
    did=installed.definitions["op_sheet"]
    d=state.store.get_definition(did)
    m=ms.Measure(source=source_id(state.store,d),name="Count",expression="rows()",level="group",operands={})
    m=ms.save(state.store,d["app_id"],m,["wavelength_nm"])
    runtime=_runtime(
        {"kind":"sheet","definition_id":did},
        f'rows=dbv.read("all")\ntotal=dbv.measure("{m.id}","all")\ndbv.publish("Totals",[{{"n":total["value"]}}],source=rows)\n',
    )
    await _run(runtime)
    assert "Error" not in _texts(runtime.notebook.cells[0]), _texts(runtime.notebook.cells[0])
    runtime.save()
    label,cid,ref=next(t for t in table_outputs(state) if t[0].endswith(" · Totals"))
    config=["publication/"+ref.output_id,dict(label=label,cid=cid,ref=ref.model_dump(mode="json"))]
    table=read_source(state,config,CancelToken())
    with sqlite3.connect(installed.path) as con:
        expected=con.execute("SELECT COUNT(*) FROM op_spectrum").fetchone()[0]
    assert int(table.rows[0]["n"])==expected and not table.writable
    assert not runtime.is_stale(runtime.notebook.cells[0].id)
    ms.save(state.store,d["app_id"],m.model_copy(update={"expression":"rows()+1"}),["wavelength_nm"])
    assert runtime.is_stale(runtime.notebook.cells[0].id)
    with pytest.raises(ValueError):
        read_source(state,config,CancelToken())


@pytest.mark.anyio
async def test_real_measurement_pipeline(installed, app_loop):  # noqa: F811
    state = get_state()
    did = installed.definitions["op_sheet"]
    row = state.store.get_connection(installed.connection_id)
    engine, meta = resolve_saved_engine(row, state.secrets)
    runtime = _runtime(
        {"kind": "sheet", "definition_id": did},
        """data=dbv.read()
points = [{"nm":r["wavelength_nm"], "percent":100*r["transmitted_mw"]/r["incident_mw"]} for r in data if r["incident_mw"] and r["transmitted_mw"] is not None]
dbv.publish("Optics",points,x="nm",y="percent",kind="scatter",source=data)
dbv.publish_scalar("Mean",sum(p["percent"] for p in points)/len(points),unit="%",source=data)
""",
    )
    await _run(runtime)
    assert "Error" not in _texts(runtime.notebook.cells[0]), _texts(
        runtime.notebook.cells[0]
    )
    runtime.save()
    book = load_notebook("Test")
    cell = book.cells[0]
    outputs = [
        o["data"][PUBLISHED_MIME]
        for o in cell.outputs
        if PUBLISHED_MIME in o.get("data", {})
    ]
    assert len(outputs) == 2, _texts(cell)
    table, scalar = [reference(book, cell, p) for p in outputs]
    assert scalar.kind == "scalar" and scalar.units["value"] == "%"
    assert table.kind == "table"
    rename_notebook("Test", "Spectra")
    source, report = linked_report(state, table)
    assert source["id"] == did
    spec = validated_json("report", report.model_dump(mode="json"), state.store)
    link = state.store.create_definition_in(source["app_id"], "report", "Linked", spec)
    reopened = ReportSpec.from_json(state.store.get_definition(link)["queryspec_json"])
    assert reopened.output == table and reopened.analyses[0].chart.type == "scatter"
    form = dashboard(state, reopened, link, "percent", "avg")
    validated_json("form", form.model_dump(mode="json"), state.store)
    assert [b.kind for b in form.layout] == ["summary", "chart", "table"]
    from dbvisual.app.form_layout_service import load_result_blocks
    blocks=load_result_blocks(form,{},state)
    assert len(blocks)==3
    result = load_report(engine, meta, reopened)
    with sqlite3.connect(installed.path) as con:
        expected = con.execute(
            "SELECT avg(100.0*transmitted_mw/incident_mw) FROM op_spectrum WHERE incident_mw<>0"
        ).fetchone()[0]
    actual = sum(r["percent"] for r in result.rows) / len(result.rows)
    assert actual == pytest.approx(expected)
    assert float(blocks[0].value)==pytest.approx(expected)
    assert scalar_inputs({"avg": scalar}, installed.connection_id)[
        "avg"
    ] == pytest.approx(actual)
    with pytest.raises(ValueError):
        resolve(table, installed.connection_id + 1)
    cell.source += "\n# change"
    save_notebook("Spectra", book)
    with pytest.raises(ValueError):
        resolve(table, installed.connection_id)
    cell.source = runtime.notebook.cells[0].source
    save_notebook("Spectra", book)
    with sqlite3.connect(installed.path) as con:
        con.execute("UPDATE op_spectrum SET incident_mw=incident_mw+1")
    with pytest.raises(ValueError):
        resolve(table, installed.connection_id)


def test_only_successful_saves_notify_linked_editors(tmp_path):
    from dbvisual.app.notebook_store import delete_notebook
    from dbvisual.app.publication_changes import Watch
    from dbvisual.notebook.document import Cell, Notebook, NotebookError

    book = Notebook(cells=[Cell(source="1")])
    save_notebook("Measure", book, tmp_path)
    from dbvisual.app.notebook_store import save_checked, saved_version
    old = load_notebook("Measure", tmp_path)
    version = saved_version("Measure", tmp_path)
    watcher = Watch([book.id], base=tmp_path)
    other = Watch(["other"], base=tmp_path)
    assert not watcher.poll() and not other.poll()
    book.cells[0].source = "2"
    save_notebook("Measure", book, tmp_path)
    assert watcher.poll() and not watcher.poll() and not other.poll()
    with pytest.raises(NotebookError):
        save_checked("Measure", old, version, tmp_path)
    assert not watcher.poll()
    delete_notebook("Measure", tmp_path)
    assert watcher.poll() and not other.poll()


def test_only_first_writer_can_save_a_given_disk_version(tmp_path):
    from dbvisual.app.notebook_store import create_notebook, save_checked, saved_version
    from dbvisual.notebook.document import NotebookError

    name = create_notebook("Optics", dir_override=tmp_path)
    before = saved_version(name, tmp_path)
    a = load_notebook(name, tmp_path)
    b = load_notebook(name, tmp_path)
    a.cells[0].source = "light = 42"
    after = save_checked(name, a, before, tmp_path)
    assert after != before
    with pytest.raises(NotebookError):
        save_checked(name, b, before, tmp_path)
    assert load_notebook(name, tmp_path).cells[0].source == "light = 42"


def test_watch_links_and_external_replacement_without_evaluating_code(tmp_path):
    import json
    from types import SimpleNamespace

    from dbvisual.app.publication_changes import Watch
    from dbvisual.notebook.document import Cell, Notebook, to_ipynb

    first = Notebook(cells=[Cell(source="raise AssertionError()")])
    second = Notebook(source={"kind": "report", "definition_id": 2})
    third = Notebook(source={"kind": "sheet", "definition_id": 3})
    path = save_notebook("First", first, tmp_path)
    save_notebook("Second", second, tmp_path)
    save_notebook("Third", third, tmp_path)
    links = {
        2: {"output": {"notebook_id": first.id}},
        3: {"bindings": {"value": {"notebook_id": second.id}}},
    }

    def get_definition(did):
        return {"queryspec_json": json.dumps(links[did])}

    state = SimpleNamespace(store=SimpleNamespace(get_definition=get_definition))
    watch = Watch([third.id], state, tmp_path)
    assert not watch.poll()
    save_notebook("Unrelated", Notebook(), tmp_path)
    assert not watch.poll()
    first.cells[0].source = "raise RuntimeError()"
    other = tmp_path / "external.part"
    other.write_text(to_ipynb(first), encoding="utf-8")
    other.replace(path)
    assert watch.poll() and not watch.poll()
    path.unlink()
    assert watch.poll() and not watch.poll()
    links[2]["output"]["notebook_id"] = third.id
    assert watch.poll() and not watch.poll()  # A cycle terminates.
