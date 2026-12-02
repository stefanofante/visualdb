"""Optimistic guards must respect each server column's equality semantics."""

from types import SimpleNamespace

import pytest
from sqlalchemy import Column, Integer, JSON, MetaData, Table, String
from sqlalchemy.dialects import mssql, mysql, oracle, postgresql
from sqlalchemy.sql.elements import Cast
from sqlalchemy.sql.sqltypes import NullType

from dbvisual.core.crud import matching


@pytest.mark.parametrize("kind,dialect", [
    (postgresql.REAL(), postgresql.dialect()),
    (mysql.FLOAT(), mysql.dialect()),
])
def test_float_guard_casts_to_the_column_type(kind, dialect):
    table = Table("item", MetaData(), Column("value", kind))
    condition, = matching(SimpleNamespace(dialect=dialect), table, {"value": 0.1})
    assert isinstance(condition.right, Cast)
    assert condition.right.type is table.c.value.type


@pytest.mark.parametrize("kind,dialect", [
    (JSON(), postgresql.dialect()),
    (NullType(), postgresql.dialect()),
    (oracle.CLOB(), oracle.dialect()),
    (oracle.BLOB(), oracle.dialect()),
    (mssql.TEXT(), mssql.dialect()),
    (mssql.XML(), mssql.dialect()),
])
def test_guard_omits_columns_without_safe_equality(kind, dialect):
    table = Table("item", MetaData(), Column("id", Integer),
                  Column("value", kind), Column("note", String(100)))
    conditions = matching(SimpleNamespace(dialect=dialect), table,
                          {"value": "original", "note": "before"})
    assert len(conditions) == 1
    assert conditions[0].left is table.c.note


def test_jsonb_remains_in_the_guard():
    table = Table("item", MetaData(), Column("value", postgresql.JSONB))
    assert len(matching(SimpleNamespace(dialect=postgresql.dialect()), table,
                        {"value": {"a": 1}})) == 1
