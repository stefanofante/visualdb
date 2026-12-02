"""Pasted cells preserve NULL and are checked against database column types."""

from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy import Boolean, Column, Integer, MetaData, Table

from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import build_view
from dbvisual.core.crud import insert_record, typed_values


def test_pasted_empty_cells_are_null(metadata, monkeypatch):
    def build(grid):
        grid.grid, grid._search = MagicMock(options={}), Mock(value="")

    monkeypatch.setattr(SheetGrid, "_build", build)
    view = build_view(build_queryspec(metadata, "customers", ["name", "city"], []), metadata)
    grid = SheetGrid(view, [])
    grid.import_tsv("name\tcity\nAnn\t\n")
    assert grid.rows[0]["name"] == "Ann"
    assert grid.rows[0]["city"] is None


@pytest.mark.parametrize("value", ["abc", "1.5", 1.5])
def test_invalid_integer_is_rejected_before_sqlite_can_store_text(engine, value):
    table = Table("typed_item", MetaData(), Column("id", Integer, primary_key=True),
                  Column("qty", Integer))
    table.create(engine)
    with pytest.raises(ValueError, match="integer"):
        insert_record(engine, table, {"id": 1, "qty": value})
    with engine.connect() as conn:
        assert conn.execute(table.select()).all() == []


@pytest.mark.parametrize("value,expected", [("FALSE", False), ("TRUE", True),
                                           ("0", False), ("1", True)])
def test_pasted_booleans_are_typed(value, expected):
    table = Table("typed_item", MetaData(), Column("active", Boolean))
    assert typed_values(table, {"active": value}) == {"active": expected}
