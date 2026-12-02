"""Read-only SQL statements and trailing comments stay usable without weakening guards."""

import pytest

from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.readonly import ensure_readonly, readonly_result


@pytest.mark.parametrize("sql", ["SELECT 1; -- end", "SELECT 1; /* end */", "VALUES (1), (2)"])
def test_readonly_sqlite_statements_and_trailing_comments(engine, sql):
    with readonly_result(engine, sql) as result:
        assert result.first()[0] == 1


@pytest.mark.parametrize("sql", [
    "PIVOT (SELECT 'a' AS category, 1 AS value) ON category USING sum(value)",
    "SUMMARIZE SELECT 1 AS value", "DESCRIBE SELECT 1 AS value",
])
def test_duckdb_readonly_introspection_and_pivot(sql):
    engine = build_engine(ConnectionConfig(dialect="duckdb", database=":memory:"))
    try:
        with readonly_result(engine, sql) as result:
            assert result.first() is not None
    finally:
        engine.dispose()


@pytest.mark.parametrize("sql", ["SELECT 1; DELETE FROM item", "DESCRIBE DELETE FROM item",
                                 "SUMMARIZE SELECT 1; CREATE TABLE item(id INTEGER)"])
def test_readonly_extra_forms_still_reject_writes(sql):
    with pytest.raises(ValueError):
        ensure_readonly(sql, "duckdb")
