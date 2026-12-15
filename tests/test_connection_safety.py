"""Connections protect the user's data: SQLite foreign keys are enforced,
a saved connection never creates a missing file, DuckDB SQL stays inside
the opened database and generated column aliases are unique.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError

from dbvisual.app.database_files import existing_database_path
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import (
    config_from_connection,
)
from dbvisual.core.compiler import compile_select
from dbvisual.core.connections import (
    ConnectionConfig,
    build_engine,
    connection_error,
)
from dbvisual.core.introspect import reflect_schema
from dbvisual.core.queryspec import Column as SpecColumn
from dbvisual.core.queryspec import QuerySpec
from dbvisual.core.readonly import readonly_result

# -- A01: SQLite foreign keys ------------------------------------------------


def _fk_database(path) -> None:
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=str(path)))
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE department (id INTEGER PRIMARY KEY)")
        conn.exec_driver_sql(
            "CREATE TABLE employee (id INTEGER PRIMARY KEY, department_id INTEGER "
            "NOT NULL REFERENCES department(id) ON DELETE CASCADE)"
        )
        conn.exec_driver_sql("INSERT INTO department VALUES (1)")
        conn.exec_driver_sql("INSERT INTO employee VALUES (10, 1)")
    engine.dispose()


def test_sqlite_user_database_enforces_foreign_keys(tmp_path) -> None:
    path = tmp_path / "hr.db"
    _fk_database(path)
    # A fresh engine, as a saved connection gets, and two pooled connections.
    engine = build_engine(
        config_from_connection({"dialect": "sqlite", "database": str(path)}, None)
    )
    with engine.connect() as first, engine.connect() as second:
        for conn in (first, second):
            assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
        with pytest.raises(IntegrityError):
            first.exec_driver_sql("INSERT INTO employee VALUES (11, 999)")
        first.rollback()
        # A declared cascade runs: deleting the parent removes its children.
        second.exec_driver_sql("DELETE FROM department WHERE id = 1")
        second.commit()
        assert first.exec_driver_sql("SELECT count(*) FROM employee").scalar() == 0
    engine.dispose()


# -- M05: a saved connection never creates the file it names ------------------


def test_saved_sqlite_connection_does_not_create_a_missing_file(tmp_path) -> None:
    missing = tmp_path / "typo.db"
    engine = build_engine(
        ConnectionConfig(dialect="sqlite", database=str(missing), must_exist=True)
    )
    with pytest.raises(OperationalError):
        engine.connect()
    assert connection_error(engine) is not None
    assert not missing.exists()
    engine.dispose()


def test_must_exist_opens_an_existing_file_with_awkward_name(tmp_path) -> None:
    path = tmp_path / "sales 2026 #1 (50%).db"
    _fk_database(path)
    engine = build_engine(
        ConnectionConfig(dialect="sqlite", database=str(path), must_exist=True)
    )
    assert connection_error(engine) is None
    with engine.begin() as conn:  # still writable
        conn.exec_driver_sql("INSERT INTO department VALUES (2)")
    engine.dispose()


def test_in_memory_database_cannot_be_saved_as_connection() -> None:
    with pytest.raises(ValueError, match="in-memory"):
        existing_database_path(":memory:")


@pytest.mark.parametrize("path", [r"\\nas\data\sales 2026.sqlite", "//nas/data/sales 2026.sqlite"])
def test_existing_sqlite_unc_path_has_no_uri_authority(path):
    from dbvisual.core.connections import _build_url

    url = _build_url(ConnectionConfig(dialect="sqlite", database=path, must_exist=True))
    assert url.database == "file:////nas/data/sales%202026.sqlite"
    assert url.query == {"mode": "rw", "uri": "true"}


# -- A07: DuckDB stays inside the opened database -----------------------------


def test_duckdb_report_query_cannot_read_local_files(tmp_path) -> None:
    secret = tmp_path / "other.csv"
    secret.write_text("a,b\n1,2\n", encoding="utf-8")
    target = str(secret).replace("\\", "/")
    engine = build_engine(
        ConnectionConfig(dialect="duckdb", database=str(tmp_path / "t.duckdb"))
    )
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE t (i INTEGER PRIMARY KEY)"))
        conn.execute(text("INSERT INTO t VALUES (1)"))
    for query in (f"SELECT * FROM read_csv('{target}')", f"SELECT * FROM '{target}'"):
        with pytest.raises(Exception, match="(?i)permission"):
            with readonly_result(engine, query) as result:
                result.all()
    # Reports on the database's own tables keep working, and so do writes.
    with readonly_result(engine, "SELECT i FROM t") as result:
        assert result.all() == [(1,)]
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO t VALUES (2)"))
    engine.dispose()


def test_duckdb_external_access_is_an_explicit_opt_in(tmp_path) -> None:
    source = tmp_path / "in.csv"
    source.write_text("a\n7\n", encoding="utf-8")
    engine = build_engine(
        ConnectionConfig(
            dialect="duckdb", database=":memory:", allow_external_access=True
        )
    )
    target = str(source).replace("\\", "/")
    with engine.connect() as conn:
        assert conn.execute(text(f"SELECT a FROM read_csv('{target}')")).scalar() == 7
    engine.dispose()


# -- M01: automatic aliases are unique ----------------------------------------


def test_related_alias_never_collides_with_a_main_column(tmp_path) -> None:
    engine = build_engine(
        ConnectionConfig(dialect="sqlite", database=str(tmp_path / "c.db"))
    )
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE department (id INTEGER PRIMARY KEY, name TEXT)"
        )
        conn.exec_driver_sql(
            "CREATE TABLE employee (id INTEGER PRIMARY KEY, department_name TEXT, "
            "department_id INTEGER REFERENCES department(id))"
        )
        conn.exec_driver_sql("INSERT INTO department VALUES (1, 'Sales')")
        conn.exec_driver_sql("INSERT INTO employee VALUES (1, 'local', 1)")
    metadata = reflect_schema(engine)
    spec = build_queryspec(
        metadata, "employee", ["department_name", "department_id"], ["department"]
    )
    aliases = [c.alias for c in spec.columns]
    assert len(set(aliases)) == len(aliases)
    with engine.connect() as conn:
        row = conn.execute(compile_select(spec, metadata, {})).mappings().one()
    assert row["department_name"] == "local" and row["department_name_2"] == "Sales"
    engine.dispose()


def test_compiler_rejects_two_columns_with_one_output_name(metadata) -> None:
    spec = QuerySpec(
        main_table="orders",
        columns=[
            SpecColumn(table="orders", name="id"),
            SpecColumn(table="orders", name="amount", alias="id"),
        ],
    )
    with pytest.raises(ValueError, match="output name 'id'"):
        compile_select(spec, metadata, {})
