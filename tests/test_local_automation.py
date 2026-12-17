import os
import sqlite3
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from dbvisual.app import automation as a
from dbvisual.app import measures
from dbvisual.app.components.measures import source_id
from dbvisual.app.report_service import ReportSpec
from dbvisual.core.queryspec import Column, QuerySpec
from dbvisual.core.rowstream import Cancelled, CancelToken
from dbvisual.meta import objects
from dbvisual.meta.store import MetadataStore


@pytest.mark.parametrize("ext", ["xlsx", "csv"])
def test_local_delivery_restart(tmp_path, ext):
    store = MetadataStore(tmp_path / "profile.db")
    store.create_all()
    state = SimpleNamespace(store=store, secrets=None)
    db = tmp_path / "local.sqlite"
    with sqlite3.connect(db) as con:
        con.execute("create table ledger(id INTEGER PRIMARY KEY, amount INTEGER)")
    cid = store.create_connection("local", "sqlite", database=str(db))
    aid = store.get_or_create_application("Lab")
    spec = QuerySpec(
        main_table="ledger",
        columns=[Column(name=k, table="ledger", alias=k) for k in ("id", "amount")],
    )
    source = store.create_definition_in(
        aid, "report", "Report", ReportSpec(connection_id=cid, spec=spec).to_json()
    )
    metric = measures.Measure(
        name="Total",
        expression="sum(amount)",
        level="group",
        source=source_id(store, store.get_definition(source)),
        operands={"amount": measures.Binding(target="amount")},
    )
    measures.save(store, aid, metric, ["id", "amount"])
    book = Workbook()
    tab = book.active
    tab.append(["id", "amount"])
    tab.append([1, 35])
    path = tmp_path / ("incoming." + ext)

    def deliver():
        if ext == "csv":
            path.write_text(f"id,amount\n1,{tab['B2'].value}\n", encoding="utf-8-sig")
        else:
            book.save(path)

    deliver()
    from dbvisual.app.sheet_service import resolve_saved_engine

    engine, _ = resolve_saved_engine(
        store.get_connection(cid), state.secrets, refresh=True
    )
    mapping = a.excel_import.Mapping(
        sheet=tab.title if ext == "xlsx" else "CSV",
        types={"id": "bigint", "amount": "bigint"},
        table="ledger",
        key=["id"],
        mode="update",
        region="A1:B2",
        columns={"A": "id", "B": "amount"},
    )
    with store.engine.begin() as conn:
        record = objects.replace(
            conn,
            aid,
            "import",
            {
                "cid": cid,
                "state": "complete",
                "target": a.excel_import.destination(engine),
                "maps": [mapping.model_dump(mode="json")],
                "path": str(path),
            },
        )
    task = a.Task(
        name="Monthly",
        trigger="file",
        mapping=record["id"],
        metric=metric.id,
        threshold=40,
        required="amount",
        source=source,
        export=str(tmp_path / "totals.csv"),
    )
    os.utime(path, (time.time() + 30,) * 2)
    with pytest.raises(ValueError, match="incomplete"):
        a.run_task(state, aid, task)
    os.utime(path, (time.time() - 10,) * 2)
    assert a.run_task(state, aid, task)["rows"] == 1
    assert not Path(task.export).exists()
    dry = a.run_task(state, aid, task)
    task = a.save(state, aid, task, enable=True, approval=dry["approval"])
    result = a.run_task(state, aid, task, dry=False)
    assert result["alert"] and int(result["value"]) == 35
    assert "1,35" in Path(task.export).read_text(encoding="utf-8-sig")
    with sqlite3.connect(db) as con:
        assert con.execute("select * from ledger").fetchall() == [(1, 35)]
    # The same notification after a restart must be recognized even when
    # the output still exists. Do not pause or replace the reviewed file.
    original = Path(task.export).read_bytes()
    with pytest.raises(ValueError, match="duplicate"):
        a.run_task(state, aid, task, dry=False)
    assert Path(task.export).read_bytes() == original
    second_runner = a.Runner(state)
    second_runner.poll()
    second_runner.poll()
    assert a.tasks(store, aid)[task.id].enabled
    assert Path(task.export).read_bytes() == original
    Path(task.export).unlink()
    with pytest.raises(ValueError, match="duplicate"):
        a.run_task(state, aid, task, dry=False)
    assert not Path(task.export).exists()
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        a.run_task(state, aid, task, dry=False, token=token)
    with pytest.raises(ValueError):
        a.run_task(state, aid, task.model_copy(update={"trigger": "commit"}))
    tab["B2"] = 42
    deliver()
    os.utime(path, (time.time() - 10,) * 2)

    def interrupt():
        raise RuntimeError("restart")

    with pytest.raises(RuntimeError):
        a.run_task(state, aid, task, dry=False, after_commit=interrupt)
    with pytest.raises(ValueError, match="duplicate"):
        a.run_task(state, aid, task, dry=False)
    assert not Path(task.export).exists()
    with sqlite3.connect(db) as con:
        assert con.execute("select amount from ledger").fetchone() == (42,)
    interrupted = next(
        v for v in a.history(store, aid).values() if v["phase"] == "committed"
    )
    with pytest.raises(ValueError, match="revision"):
        a.acknowledge(store, aid, task, interrupted)
    paused = a.save(state, aid, task)
    reviewed = a.acknowledge(store, aid, paused, interrupted)
    assert reviewed["phase"] == "reviewed" and not Path(task.export).exists()
    with pytest.raises(ValueError, match="revision"):
        a.acknowledge(store, aid, paused, interrupted)
    task = a.save(
        state,
        aid,
        paused,
        enable=True,
        approval=a.run_task(state, aid, paused)["approval"],
    )
    with pytest.raises(ValueError, match="duplicate"):
        a.run_task(state, aid, task, dry=False)
    with a._lock(store, aid, task.id), pytest.raises(ValueError, match="overlap"):
        a.run_task(state, aid, task, dry=False)
    tab["B2"] = 43
    deliver()
    os.utime(path, (time.time() - 10,) * 2)
    assert int(a.run_task(state, aid, task, dry=False)["value"]) == 43
    with sqlite3.connect(db) as con:
        assert con.execute("select amount from ledger").fetchone() == (43,)
    from dbvisual.app.sheet_service import SheetSpec
    from dbvisual.core.events import CrudEvent

    sheet = store.create_definition_in(
        aid, "sheet", "Entry", SheetSpec(connection_id=cid, spec=spec).to_json()
    )
    on_save = a.Task(
        name="change",
        source=source,
        metric=metric.id,
        trigger="commit",
        watch=sheet,
        threshold=50,
    )
    on_save = a.save(
        state,
        aid,
        on_save,
        enable=True,
        approval=a.run_task(state, aid, on_save)["approval"],
    )
    runner = a.Runner(state)
    runner.committed(CrudEvent("updated", "ledger"))
    assert runner.pending.empty()
    runner.committed(CrudEvent("updated", "ledger", definition_id=sheet))
    runner.poll()
    matches = [r for r in a.history(store, aid).values() if r["task"] == on_save.id]
    assert len(matches) == 1 and matches[0]["phase"] == "done" and matches[0]["alert"]
    # An event delivered while another worker owns this rule's lock must
    # survive the poll. A second rule watching the same sheet runs only once.
    peer = a.Task(name="Other", source=source, trigger="commit", watch=sheet)
    peer = a.save(
        state, aid, peer, enable=True, approval=a.run_task(state, aid, peer)["approval"]
    )

    def deliveries(rule):
        return [r for r in a.history(store, aid).values() if r["task"] == rule.id]

    with a._lock(store, aid, on_save.id):
        runner.committed(CrudEvent("updated", "ledger", definition_id=sheet))
        runner.poll()
        assert len(deliveries(on_save)) == 1 and len(deliveries(peer)) == 1
    runner.poll()
    runner.poll()
    assert len(deliveries(on_save)) == 2 and len(deliveries(peer)) == 1
    # A deferred event cannot run against a newly approved revision.
    with a._lock(store, aid, on_save.id):
        runner.committed(CrudEvent("updated", "ledger", definition_id=sheet))
        runner.poll()
        a.save(state, aid, on_save, enable=True, approval=on_save.approval)
    runner.poll()
    assert len(deliveries(on_save)) == 2 and len(deliveries(peer)) == 2
    runner.close()
    paused = a.save(state, aid, task)
    with pytest.raises(ValueError, match="paused"):
        a.run_task(state, aid, paused, dry=False)
    engine.dispose()
    store.engine.dispose()


def test_rotating_history_cannot_replay_an_old_delivery(tmp_path):
    store = MetadataStore(tmp_path / "profile.db")
    aid = store.get_or_create_application("Lab")

    def delivery(i):
        return {"task": "scheduled", "delivery": objects.digest(i)}

    for i in range(102):
        run = a.checkpoint(store, aid, delivery(i), "started")
        a.checkpoint(store, aid, run, "done")
    assert len(a.history(store, aid)) == 100
    store.engine.dispose()
    store = MetadataStore(tmp_path / "profile.db")
    with pytest.raises(ValueError, match="duplicate"):
        a.checkpoint(store, aid, delivery(0), "started")
    store.engine.dispose()


def test_italian_dst():
    task = a.Task(
        name="mattina", source=1, trigger="daily", zone="Europe/Rome", hour=2, minute=30
    )

    def check(m, d, h):
        return a.schedule(task, datetime(2026, m, d, h, 30, tzinfo=UTC))

    assert check(3, 28, 1)[1].day == 30
    task.catch_up = True
    assert not check(3, 29, 1)[0]
    task.catch_up = False
    assert check(10, 25, 0)[0] == "2026-10-25"
    assert not check(10, 25, 1)[0]


def test_csv_is_literal_and_bounded():
    from dbvisual.core.excel import inspect_bytes

    book = inspect_bytes(b'id;value\n00123;"=1+2"\n', ".csv")
    assert book.cell("CSV!A2").value == "00123"
    assert book.cell("CSV!B2").value == "=1+2" and not book.cell("CSV!B2").formula
    with pytest.raises(ValueError):
        inspect_bytes(b"id,value\n1,2\n3\n", ".csv")


def test_missed():
    rule = a.Task(name="daily", source=1, trigger="daily", hour=7)
    now = datetime(2026, 1, 1, 10, tzinfo=UTC)
    assert not a.schedule(rule, now)[0]
    rule.catch_up = True
    assert a.schedule(rule, now)[0] == "2026-01-01"


def test_interrupted_export_never_publishes_partial_data_or_replaces_a_competitor(tmp_path):
    target = tmp_path / "quantities.csv"

    def interrupt():
        yield {"n": 123}
        assert not target.exists()
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        a.emit_csv(interrupt(), ["n"], target)
    assert not list(tmp_path.iterdir())
    token = CancelToken()
    with pytest.raises(Cancelled):
        a.emit_csv([{"n": 123}], ["n"], target, token=token, before_publish=token.cancel)
    assert not list(tmp_path.iterdir())
    with pytest.raises(FileExistsError):
        a.emit_csv([{"n": 123}], ["n"], target,
                   before_publish=lambda: target.write_bytes(b"other"))
    assert target.read_bytes() == b"other" and list(tmp_path.iterdir()) == [target]


def test_edit_during_dispatch_preserves_new_rule_and_other_pending_events(tmp_path, monkeypatch):
    from dbvisual.core.events import CrudEvent

    store = MetadataStore(tmp_path / "profile.db")
    store.create_all()
    state = SimpleNamespace(store=store)
    aid = store.get_or_create_application("Lab")
    with store.engine.begin() as conn:
        for name in ("One", "Two"):
            task = a.Task(name=name, source=1, trigger="commit", enabled=True)
            objects.replace(conn, aid, "task", task.model_dump(mode="json"))
    seen = []

    def edit_while_running(state, aid, task, **kwargs):
        seen.append(task.id)
        if len(seen) == 1:
            a.save(state, aid, task.model_copy(update={"name": "Edited"}))
            raise ValueError("paused")

    monkeypatch.setattr(a, "run_task", edit_while_running)
    runner = a.Runner(state)
    runner.committed(CrudEvent("updated", "orders", definition_id=1))
    runner.poll()
    assert len(set(seen)) == 2
    assert a.tasks(store, aid)[seen[0]].name == "Edited"
    runner.close()
    store.engine.dispose()
