"""A reviewed DDL statement and the data load that follows it fail apart."""

from __future__ import annotations


import pytest
from sqlalchemy import text

from dbvisual.app.schema_service import (
    csv_create_table_ddl,
)
from dbvisual.core import schema_ddl
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.introspect import reflect_schema
from dbvisual.core.schema_ddl import (
    DDLFollowUpError,
    DDLPermissionError,
    compose_drop_table,
    execute_ddl,
)


@pytest.fixture
def db():
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=":memory:"))
    yield engine
    engine.dispose()


_CSV = "code,name,qty\n001,Pen,3\n002,Book,7\n003,Pen,\n"


# -- M06: a failed load after CREATE TABLE -----------------------------------


def test_rejected_statement_and_failed_load_are_told_apart(db) -> None:
    with pytest.raises(DDLPermissionError, match="rejected the statement"):
        execute_ddl(db, "CREATE TABL nonsense")

    sql, _ = csv_create_table_ddl(db.dialect, "items", _CSV)

    def failing_load(_conn):
        raise ValueError("row 3 is not a number")

    with pytest.raises(DDLFollowUpError, match="row 3 is not a number") as failed:
        execute_ddl(db, sql, after_ddl=failing_load)
    assert failed.value.object_kept is False
    assert "items" not in reflect_schema(db).tables  # rolled back with the load


def test_failed_load_is_compensated_where_ddl_commits_implicitly(
    db, monkeypatch
) -> None:
    # SQLite stands in for MySQL/Oracle: treat its DDL as already committed.
    monkeypatch.setattr(schema_ddl, "_IMPLICIT_COMMIT_DDL", {"sqlite"})
    with db.begin() as conn:
        conn.execute(text("CREATE TABLE items (code TEXT)"))  # "survived" the load

    def failing_load(_conn):
        raise ValueError("bad row")

    undo = compose_drop_table(db.dialect, "items")
    with pytest.raises(DDLFollowUpError, match="was undone") as failed:
        execute_ddl(db, "SELECT 1", after_ddl=failing_load, undo_sql=undo)
    assert failed.value.object_kept is False
    assert "items" not in reflect_schema(db).tables

    # Without a compensation (or when it fails) the error says the object stays.
    with pytest.raises(DDLFollowUpError, match="still in the database") as kept:
        execute_ddl(db, "SELECT 1", after_ddl=failing_load)
    assert kept.value.object_kept is True
    with pytest.raises(DDLFollowUpError) as kept:
        execute_ddl(
            db, "SELECT 1", after_ddl=failing_load, undo_sql="DROP TABLE missing"
        )
    assert kept.value.object_kept is True
