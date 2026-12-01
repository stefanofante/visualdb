"""Optimistic locking on date and time columns of a pre-existing SQLite file.

SQLite stores dates and times as text. Other tools write ``08:30:00`` where
SQLAlchemy writes ``08:30:00.000000``, so a guard that compared text reported a
conflict on a row nobody had touched. These tests use a file created with the
``sqlite3`` module, as a user's existing database would be.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, time

import pytest

from dbvisual.app.editor_changes import read_conflicts, reconcile
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import (
    apply_batch,
    build_operations,
    build_view,
    config_from_connection,
)
from dbvisual.core.connections import build_engine
from dbvisual.core.crud import ConflictError, _time_texts, delete_record, update_record
from dbvisual.core.introspect import reflect_schema

_ROWS = """
insert into shift values (1, 'plain',  '08:30:00',        '2024-01-02 03:04:05');
insert into shift values (2, 'short',  '08:30',           '2024-01-02T03:04:05');
insert into shift values (3, 'millis', '08:30:00.120',    '2024-01-02 03:04:05.120');
insert into shift values (4, 'micros', '08:30:00.123456', '2024-01-02 03:04:05.123456');
insert into shift values (5, 'empty',  NULL,              NULL);
"""


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "existing.db"
    con = sqlite3.connect(path)
    con.executescript(
        "create table shift (id integer primary key, name text, "
        "starts time, updated datetime);" + _ROWS
    )
    con.commit()
    con.close()
    engine = build_engine(
        config_from_connection({"dialect": "sqlite", "database": str(path)}, None)
    )
    metadata = reflect_schema(engine)
    spec = build_queryspec(metadata, "shift", ["name", "starts", "updated"], [])
    yield engine, metadata.tables["shift"], build_view(spec, metadata), path
    engine.dispose()


def _load(engine, table, pk):
    with engine.connect() as conn:
        return dict(
            conn.execute(table.select().where(table.c.id == pk)).mappings().one()
        )


def _stored(path, pk):
    con = sqlite3.connect(path)
    try:
        return con.execute(
            "select name, starts, updated from shift where id = ?", (pk,)
        ).fetchone()
    finally:
        con.close()


def _form_values(record):
    """What a form submits: dates and times as the ISO text shown in the inputs."""
    return {
        k: v.isoformat() if isinstance(v, (datetime, time)) else v
        for k, v in record.items()
    }


@pytest.mark.parametrize("pk", [1, 2, 3, 4, 5])
def test_saving_an_untouched_time_does_not_conflict(db, pk) -> None:
    engine, table, view, path = db
    original = _load(engine, table, pk)
    before = _stored(path, pk)
    edited = {**_form_values(original), "name": "renamed"}

    ops = build_operations(
        view,
        table,
        inserts=[],
        updates=[edited],
        deletes=[],
        update_originals=[original],
    )
    apply_batch(engine, ops)  # raised ConflictError before the fix

    after = _stored(path, pk)
    assert after[0] == "renamed"
    # Columns the user did not change keep their stored text exactly.
    assert after[1:] == before[1:]
    assert _load(engine, table, pk)["starts"] == original["starts"]


def test_an_edited_time_is_saved_and_reloads(db) -> None:
    engine, table, view, _path = db
    original = _load(engine, table, 1)
    edited = {
        **_form_values(original),
        "starts": "09:15:30",
        "updated": "2025-06-07T08:09:10",
    }
    ops = build_operations(
        view,
        table,
        inserts=[],
        updates=[edited],
        deletes=[],
        update_originals=[original],
    )
    assert ops[0].values["starts"] == time(9, 15, 30)  # typed before review
    apply_batch(engine, ops)
    saved = _load(engine, table, 1)
    assert saved["starts"] == time(9, 15, 30)
    assert saved["updated"] == datetime(2025, 6, 7, 8, 9, 10)

    # A second save, from the reloaded record, is clean as well.
    again = {**_form_values(saved), "name": "twice"}
    apply_batch(
        engine,
        build_operations(
            view,
            table,
            inserts=[],
            updates=[again],
            deletes=[],
            update_originals=[saved],
        ),
    )
    assert _load(engine, table, 1)["name"] == "twice"


@pytest.mark.parametrize("pk", [1, 4, 5])
def test_a_real_concurrent_change_is_still_a_conflict(db, pk) -> None:
    engine, table, view, path = db
    original = _load(engine, table, pk)
    con = sqlite3.connect(path)  # another program changes the time meanwhile
    con.execute("update shift set starts = '10:00:00' where id = ?", (pk,))
    con.commit()
    con.close()

    edited = {**_form_values(original), "name": "mine"}
    ops = build_operations(
        view,
        table,
        inserts=[],
        updates=[edited],
        deletes=[],
        update_originals=[original],
    )
    with pytest.raises(ConflictError):
        apply_batch(engine, ops)
    assert _stored(path, pk)[0] != "mine"  # nothing was written

    conflicts = read_conflicts(engine, ops)
    assert [c.index for c in conflicts] == [0]
    assert conflicts[0].current["starts"] == time(10, 0)
    # Keeping the local name over the database's new time writes just the name.
    retry = reconcile(conflicts[0], keep_local={"name"})
    assert retry.values["name"] == "mine" and retry.values["starts"] == time(10, 0)
    apply_batch(engine, [retry])
    assert _stored(path, pk)[:2] == ("mine", "10:00:00")


def test_no_false_conflict_is_reported_when_another_row_conflicts(db) -> None:
    engine, table, view, path = db
    first, second = _load(engine, table, 1), _load(engine, table, 2)
    con = sqlite3.connect(path)
    con.execute("update shift set name = 'theirs' where id = 2")
    con.commit()
    con.close()
    ops = build_operations(
        view,
        table,
        inserts=[],
        updates=[
            {**_form_values(first), "name": "a"},
            {**_form_values(second), "name": "b"},
        ],
        deletes=[],
        update_originals=[first, second],
    )
    with pytest.raises(ConflictError):
        apply_batch(engine, ops)
    # Only the row that really changed is offered for reconciliation.
    assert [c.op.pk_values["id"] for c in read_conflicts(engine, ops)] == [2]


def test_guarded_update_and_delete_match_any_stored_spelling(db) -> None:
    engine, table, _view, path = db
    for pk in (1, 2, 3, 4):
        loaded = _load(engine, table, pk)
        guard = {"starts": loaded["starts"], "updated": loaded["updated"]}
        assert update_record(engine, table, {"id": pk}, {"name": "x"}, guard) == 1
        assert delete_record(engine, table, {"id": pk}, guard) == 1
    # NULL is matched as NULL, and a stale guard still fails.
    assert (
        delete_record(engine, table, {"id": 5}, {"starts": None, "updated": None}) == 1
    )
    assert _stored(path, 5) is None


def test_time_spellings_cover_fraction_lengths() -> None:
    assert _time_texts(time(8, 30)) == [
        "08:30:00.0",
        "08:30:00.00",
        "08:30:00.000",
        "08:30:00.0000",
        "08:30:00.00000",
        "08:30:00.000000",
        "08:30:00",
        "08:30",
    ]
    assert _time_texts(time(8, 30, 0, 120000)) == [
        "08:30:00.12",
        "08:30:00.120",
        "08:30:00.1200",
        "08:30:00.12000",
        "08:30:00.120000",
    ]
    assert _time_texts(time(8, 30, 0, 123456)) == ["08:30:00.123456"]
