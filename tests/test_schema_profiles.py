"""Schema selection, read-only views, and upgrades of existing metadata stores."""

import sqlite3

import pytest
from sqlalchemy import select

from dbvisual.app.connection_profiles import row_values
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import build_view, resolve_engine, clear_engine_cache
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.crud import insert_record
from dbvisual.core.introspect import reflect_schema
from dbvisual.meta.store import MetadataStore


def test_default_reflection_includes_readonly_views(engine):
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE VIEW v_customers AS SELECT * FROM customers")
    metadata = reflect_schema(engine)
    view = metadata.tables["v_customers"]
    assert view.info["read_only"] is True
    spec = build_queryspec(metadata, "v_customers", ["name"], [])
    assert build_view(spec, metadata).writable_fields(True) == set()
    with engine.connect() as conn:
        assert len(conn.execute(select(view)).all()) == 3
    with pytest.raises(ValueError, match="read-only"):
        insert_record(engine, view, {"id": 4, "name": "Dan"})


def test_duckdb_selected_schemas_and_views_have_qualified_names(tmp_path):
    engine = build_engine(ConnectionConfig(dialect="duckdb", database=str(tmp_path / "schemas.duckdb")))
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE SCHEMA sales; CREATE SCHEMA archive")
            conn.exec_driver_sql("CREATE TABLE sales.item(id INTEGER PRIMARY KEY, name VARCHAR)")
            conn.exec_driver_sql("CREATE TABLE archive.item(id INTEGER PRIMARY KEY)")
            conn.exec_driver_sql("CREATE VIEW sales.v_item AS SELECT * FROM sales.item")
            conn.exec_driver_sql("INSERT INTO sales.item VALUES (1, 'Pen')")
        metadata = reflect_schema(engine, schemas=["sales", "archive"])
        assert set(metadata.tables) == {"sales.item", "archive.item", "sales.v_item"}
        assert metadata.tables["sales.v_item"].info["read_only"] is True
        with engine.connect() as conn:
            assert conn.execute(select(metadata.tables["sales.item"].c.name)).scalar_one() == "Pen"
    finally:
        engine.dispose()


def test_legacy_metadata_is_migrated_without_losing_profiles(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE connections(id INTEGER PRIMARY KEY, name VARCHAR(200) NOT NULL UNIQUE,
              dialect VARCHAR(50) NOT NULL, host VARCHAR(255), port INTEGER,
              database VARCHAR(500), username VARCHAR(255), options TEXT);
            INSERT INTO connections VALUES (42, 'saved', 'postgresql', 'localhost', 5432,
              'shop', 'reader', '{"sslmode":"require"}');
        """)
    store = MetadataStore(path)
    row = store.get_connection(42)
    assert row["schemas"] == []
    assert row["options"] == {"sslmode": "require"}
    store.update_connection(42, schemas=["sales", "archive"])
    store.engine.dispose()
    reopened = MetadataStore(path)
    assert reopened.get_connection(42)["schemas"] == ["sales", "archive"]
    with reopened.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA user_version").scalar_one() == 1
    reopened.engine.dispose()


def test_newer_metadata_version_is_refused(tmp_path):
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA user_version = 999")
    with pytest.raises(ValueError, match="newer"):
        MetadataStore(path)


def test_schema_list_roundtrip_and_profile_normalization(tmp_path):
    store = MetadataStore(tmp_path / "profiles.db")
    values = row_values({"name": "selected", "schemas": ["sales", "archive"]})
    assert values["schemas"] == ["sales", "archive"]
    cid = store.create_connection(dialect="duckdb", **values)
    assert store.get_connection(cid)["schemas"] == ["sales", "archive"]
    store.engine.dispose()


def test_saved_schema_list_is_used_when_resolving_a_connection(tmp_path):
    path = tmp_path / "saved.duckdb"
    engine = build_engine(ConnectionConfig(dialect="duckdb", database=str(path)))
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE SCHEMA sales; CREATE TABLE sales.item(id INTEGER)")
    engine.dispose()
    try:
        _, metadata = resolve_engine({"id": 91, "dialect": "duckdb", "database": str(path),
                                      "schemas": ["sales"]}, None)
        assert set(metadata.tables) == {"sales.item"}
    finally:
        clear_engine_cache()
