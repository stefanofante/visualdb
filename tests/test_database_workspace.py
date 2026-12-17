"""Exercise the opening and resource boundary on real, independently read files."""

import os
import shutil
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from sqlalchemy import event

from dbvisual.app import catalog, cli
from dbvisual.app.open_database import (
    ChooseEngine,
    ChooseProfile,
    Replacement,
    open_local,
    open_saved,
    saved_engine,
)
from dbvisual.app.sheet_service import clear_engine_cache, resolve_saved_engine
from dbvisual.app.state import AppState
from dbvisual.core.connections import ConnectionConfig, _build_url
from dbvisual.core.resources import captions, details, endpoint
from dbvisual.meta.secrets import SecretStore
from dbvisual.meta.store import MetadataStore


@pytest.mark.parametrize("route", ["/connections", "/demo/acustica"])
def test_initial_response_redirects_before_webview_binds_drop(monkeypatch, route):
    from dbvisual.app import workspace
    from dbvisual.app.pages.connections import index

    monkeypatch.setattr(workspace, "catalogue", route)
    response = index()
    assert response.status_code == 307
    assert response.headers["location"] == route


@pytest.fixture
def state(tmp_path):
    store = MetadataStore(tmp_path / "metadata.db")
    yield AppState(store, SecretStore(use_keyring=False, data_dir=tmp_path))
    clear_engine_cache()
    store.engine.dispose()


def make(path, value="Rossi"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("create table Customers(id integer primary key, name text)")
        db.execute("insert into Customers values(1,?)", (value,))
        db.execute("create view Names as select name from Customers")
    return path


def read(path):
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute("select name from Customers where id=1").fetchone()[0]


def test_extensionless_and_alias_relative_persistence(tmp_path, state, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = make(tmp_path / "Customers" / "Production")
    cid = open_local(state, "Customers/Production")
    state.store.update_binding(cid, alias="Sales", recent=0)
    row = state.store.get_connection(cid)
    assert row["last_opened"] and not row["recent"]
    assert row["database"] == str(path.resolve())
    assert open_local(state, str(path.absolute())) == cid
    reopened = MetadataStore(tmp_path / "metadata.db")
    try:
        assert reopened.get_connection(cid)["resource_id"] == row["resource_id"]
        assert reopened.get_connection(cid)["alias"] == "Sales"
        assert reopened.get_connection(cid)["recent"] == 1
        assert len(reopened.list_connections()) == 1
    finally:
        reopened.engine.dispose()
    assert read(path) == "Rossi"


def test_link_and_case(tmp_path, state):
    original = make(tmp_path / "Sales.db")
    cid = open_local(state, str(original))
    mixed = tmp_path / "sales.db"
    if not mixed.exists():
        make(mixed)
        assert open_local(state, str(mixed)) != cid
    else:
        assert open_local(state, str(mixed)) == cid
    alias = tmp_path / "different.db"
    try:
        alias.symlink_to(original)
    except OSError:
        pytest.skip("This Windows account cannot create symbolic links")
    assert open_local(state, str(alias)) == cid


def test_missing_folder_invalid_and_disconnected(tmp_path, state):
    path = tmp_path / "unknown.db"
    with pytest.raises(FileNotFoundError):
        open_local(state, str(path))
    assert not path.exists()
    with pytest.raises(IsADirectoryError):
        open_local(state, str(tmp_path))
    path.write_bytes(b"not a database")
    with pytest.raises(ChooseEngine):
        open_local(state, str(path))
    assert not state.store.list_connections()
    path.unlink()
    cid = open_local(state, str(make(path)))
    old = state.store.get_connection(cid)
    moved = path.rename(tmp_path / "renamed")
    with pytest.raises(FileNotFoundError):
        open_saved(state, cid)
    assert not path.exists()
    assert state.store.get_connection(cid) == old
    with pytest.raises(Replacement):
        open_local(state, str(moved))
    new = open_local(state, str(moved), separate=True)
    assert new != cid and read(moved) == "Rossi"


def test_duckdb_header_and_isolated_catalog(tmp_path, state):
    import duckdb

    path = tmp_path / "unknown.sqlite"
    with duckdb.connect(str(path)) as db:
        db.execute("create table Customers(id int primary key, name varchar)")
        db.execute("insert into Customers values (1,'Duck')")
        db.execute("create view Names as select name from Customers")
    cid = open_local(state, str(path))
    row = state.store.get_connection(cid)
    assert row["dialect"] == "duckdb"
    items, more = catalog.relations(row, state.secrets)
    assert not more
    assert [(r.name, r.columns, r.view) for r in items] == [
        ("Customers", 2, False),
        ("Names", 1, True),
    ]
    engine, md = resolve_saved_engine(row, state.secrets, table="Customers")
    assert list(md.tables) == ["Customers"]
    with engine.begin() as conn:
        conn.exec_driver_sql("update Customers set name='Lake' where id=1")
    clear_engine_cache()
    with duckdb.connect(str(path), read_only=True) as db:
        assert db.execute("select name from Customers").fetchone() == ("Lake",)
    path.unlink()
    with pytest.raises(FileNotFoundError):
        open_saved(state, cid)
    assert not path.exists()


def test_identical_copies_backup_multiple_profiles_and_replacement(tmp_path, state):
    paths = [
        tmp_path / name / "Production.db" for name in ("Rossi", "Bianchi", "Backup")
    ]
    make(paths[0])
    for path in paths[1:]:
        path.parent.mkdir()
        shutil.copy2(paths[0], path)
    ids = [open_local(state, str(p)) for p in paths]
    rows = state.store.list_connections()
    assert len(set(ids)) == len({r["resource_id"] for r in rows}) == 3
    assert [captions(rows)[k] for k in ids] == [
        f"Production.db — {p.parent.name}" for p in paths
    ]
    second = state.store.create_connection(
        "Reporting", "sqlite", database=str(paths[0]), schemas=["main"]
    )
    assert state.store.get_connection(second)["resource_id"] == rows[0]["resource_id"]
    with pytest.raises(ChooseProfile) as exc:
        open_local(state, str(paths[0]))
    assert {r["id"] for r in exc.value.rows} == {second, ids[0]}
    stale = state.store.get_connection(ids[1])
    engine = saved_engine(stale, state.secrets)
    make(tmp_path / "replacement", "Replaced").replace(paths[1])
    with pytest.raises(ValueError):
        open_saved(state, ids[1])
    with pytest.raises(ValueError), engine.begin() as con:
        con.exec_driver_sql("delete from Customers")
    engine.dispose()
    with pytest.raises(Replacement):
        open_local(state, str(paths[1]))
    fresh = open_local(state, str(paths[1]), separate=True)
    assert fresh not in ids
    assert not catalog.definitions(state.store, fresh)
    assert [read(path) for path in paths] == ["Rossi", "Replaced", "Rossi"]


def test_delayed_save_and_result_bound_to_original(tmp_path, state):
    files = [make(tmp_path / name / "shop.db", name) for name in ("Rossi", "Bianchi")]
    ids = [open_local(state, str(p)) for p in files]
    rows = [state.store.get_connection(i) for i in ids]
    engines = [
        resolve_saved_engine(row, state.secrets, table="Customers")[0] for row in rows
    ]
    started, resume = Event(), Event()

    def update(original):
        started.set()
        assert resume.wait(10)
        with original.begin() as db:
            db.exec_driver_sql("update Customers set name='After' where id=1")
            return db.exec_driver_sql("select name from Customers").scalar_one()

    with ThreadPoolExecutor() as pool:
        future = pool.submit(update, engines[0])
        assert started.wait(10)
        assert open_saved(state, ids[1]) == ids[1]
        with engines[1].begin() as db:
            db.exec_driver_sql("update Customers set name='Active' where id=1")
        assert [read(path) for path in files] == ["Rossi", "Active"]
        resume.set()
        assert future.result() == "After"
    assert [read(path) for path in files] == ["After", "Active"]


def test_readonly_and_catalog_paging(tmp_path, state):
    path = make(tmp_path / "readonly.db")
    with closing(sqlite3.connect(path)) as db, db:
        for index in range(101):
            db.execute(f"create table test_{index}(x int)")
    path.chmod(0o444)
    try:
        row = state.store.get_connection(open_local(state, str(path)))
        assert row["read_only"]
        engine, md = resolve_saved_engine(row, state.secrets, table="Customers")
        assert md.tables["Customers"].info["read_only"]
        statements = []
        event.listen(
            engine,
            "before_cursor_execute",
            lambda c, cu, s, *args: statements.append(s),
        )
        with engine.connect() as conn:
            objects, more = catalog.page(conn, None, "test_", 40, False, True)
            assert len(objects) == 40 and more
            assert not any("from customers" in s.lower() for s in statements)
            with pytest.raises(Exception, match="readonly"):
                conn.exec_driver_sql("delete from Customers")
        assert read(path) == "Rossi"
    finally:
        path.chmod(0o666)


def test_servers_effective_context_and_private_options(state):
    row = dict(
        name="prod",
        dialect="postgresql",
        host="Server01",
        database="prod",
        username="reader",
    )
    assert endpoint(row) == endpoint(dict(row, host="server01", port=5432))
    for options in (
        dict(host="server02"),
        dict(username="admin"),
        dict(port=5433),
        dict(schemas=["archive"]),
        dict(options={"role": "readonly"}),
        dict(options={"service_name": "other"}),
    ):
        assert endpoint(row) != endpoint({**row, **options})
    secret = dict(row, options={"password": "invisible", "token": "invisible"})
    assert endpoint(row) == endpoint(secret) and "invisible" not in details(secret)
    assert (
        _build_url(
            ConnectionConfig(
                dialect="sqlite", database=r"\\host\share\x.db", must_exist=True
            )
        ).database
        == "file:////host/share/x.db"
    )


def test_upgrade_v1241_preserves_ids_and_definitions(tmp_path):
    path = make(tmp_path / "production.db")
    meta = tmp_path / "metadata.db"
    with closing(sqlite3.connect(meta)) as db, db:
        db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE connections(id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                dialect TEXT NOT NULL, host TEXT, port INTEGER, database TEXT, username TEXT,
                options TEXT, schemas TEXT NOT NULL DEFAULT '[]');
        """)
        db.execute(
            "insert into connections(id,name,dialect,database) values (42,'old','sqlite',?)",
            (str(path),),
        )
    original = MetadataStore(meta)
    did = original.create_definition_in(
        "Default", "sheet", "Customers", '{"connection_id":42}'
    )
    rid = original.get_connection(42)["resource_id"]
    original.engine.dispose()
    reopened = MetadataStore(meta)
    assert reopened.get_connection(42)["resource_id"] == rid
    assert [d["id"] for d in catalog.definitions(reopened, 42)] == [did]
    reopened.engine.dispose()


def test_cli_accepts_an_existing_path(monkeypatch, tmp_path):
    from dbvisual.app import main

    path = make(tmp_path / "with spaces.db")
    seen = []
    monkeypatch.setattr(sys, "argv", ["dbvisual", os.fspath(path)])
    monkeypatch.setattr(main, "run", lambda **kw: seen.append(kw["database"]))
    cli.main()
    assert seen == [str(path)]
