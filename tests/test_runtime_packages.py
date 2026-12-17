import io
import sqlite3
import zipfile
from types import SimpleNamespace

import pytest

from dbvisual.app import packages as p
from dbvisual.app.form_service import FieldConfig, FormSpec
from dbvisual.core.queryspec import Column, QuerySpec
from dbvisual.meta.store import MetadataStore


def test_install_and_upgrade(tmp_path):
    store = MetadataStore(tmp_path / "profile.db")
    store.create_all()
    state = SimpleNamespace(store=store, secrets=None)

    def create(name, table="sales"):
        path = tmp_path / (name + ".sqlite")
        with sqlite3.connect(path) as db:
            db.execute(f"create table {table}(id integer primary key, title text)")
            db.execute(f"insert into {table} values(1,'local')")
        return store.create_connection(
            name,
            "sqlite",
            database=str(path),
            options={"token": "sentinel-credentials"},
        )

    cid = create("old")
    new = create("new")
    bad = create("bad", "absent")
    app = store.get_or_create_application("Original")
    q = QuerySpec(
        main_table="sales",
        columns=[Column(name=k, table="sales") for k in ("id", "title")],
    )
    model = FormSpec(
        connection_id=cid,
        spec=q,
        fields=[FieldConfig(field="id"), FieldConfig(field="title")],
    )
    k = store.create_definition_in(app, "form", "Entry", model.to_json())
    pkg = p.package(state, app, name="Local", menu=[k], allow_edits=True)
    raw = p.archive(pkg)
    assert p.inspect_package(raw) == pkg
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        body = z.read("application.json")
        assert b"sentinel" not in body and b"local.sqlite" not in body
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as other:
            other.writestr("manifest.json", z.read("manifest.json"))
            other.writestr("application.json", body + b" ")
        with pytest.raises(ValueError):
            p.inspect_package(output.getvalue())
    with pytest.raises((KeyError, ValueError, LookupError)):
        p.install(state, pkg, {cid: bad}, name="Invalid")
    from copy import deepcopy

    altered = deepcopy(pkg)
    altered["definitions"][0].pop("schema")
    with pytest.raises(ValueError, match="schema"):
        p.archive(altered)
    for i, ddl in enumerate(
        (
            "id integer primary key, title integer",
            "id integer, title text",
            "id integer primary key, title text NOT NULL",
        )
    ):
        file = tmp_path / f"schema{i}.sqlite"
        with sqlite3.connect(file) as db:
            db.execute(f"create table sales({ddl})")
        other = store.create_connection(f"schema{i}", "sqlite", database=str(file))
        with pytest.raises(ValueError, match="schema"):
            p.install(state, pkg, {cid: other}, name="Invalid")
    dest = p.install(state, pkg, {cid: new}, name="Alongside")
    key = store.list_definitions(dest)[0]["id"]
    assert key != k
    assert p.authorize(store, dest, key, "view")[2]["id"] == new
    for action in ("edit", "designer", "export", "run"):
        with pytest.raises(PermissionError):
            p.authorize(store, dest, key, action)
    with pytest.raises(PermissionError):
        p.authorize(store, dest, k, "view")

    def fail():
        raise RuntimeError("interrupt")

    with pytest.raises(RuntimeError):
        p.install(
            state,
            pkg,
            {cid: new},
            name="Alongside",
            allow_edits=True,
            upgrade=dest,
            interrupt=fail,
        )
    with pytest.raises(PermissionError):
        p.authorize(store, dest, key, "edit")
    p.install(state, pkg, {cid: new}, name="Alongside", allow_edits=True, upgrade=dest)
    assert p.authorize(store, dest, key, "edit")[2]["id"] == new
    assert sqlite3.connect(tmp_path / "new.sqlite").execute(
        "select * from sales"
    ).fetchall() == [(1, "local")]
    with pytest.raises(ValueError):
        p.archive({**pkg, "name": "https://host/?token=sentinel"})
    from dbvisual.app.runtime import read

    with sqlite3.connect(tmp_path / "new.sqlite") as db:
        db.execute("ALTER TABLE sales RENAME TO old_sales")
        db.execute("CREATE TABLE sales(id integer primary key, title integer)")
    with pytest.raises(PermissionError, match="schema"):
        read(state, dest, key)
    store.engine.dispose()
