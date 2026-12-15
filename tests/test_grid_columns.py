"""Literal dotted names and generated columns retain their database semantics."""

from nicegui import Client, background_tasks, ui
from nicegui.page import page
from sqlalchemy import Column, Computed, Integer, MetaData, Table

from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import build_view


def test_grid_treats_dotted_column_names_literally(engine, monkeypatch):
    monkeypatch.setattr(background_tasks, "create_or_defer", lambda coroutine, **_: coroutine.close())
    metadata = MetaData()
    table = Table("dotted", metadata, Column("id", Integer, primary_key=True), Column("a.b", Integer))
    table.create(engine)
    view = build_view(build_queryspec(metadata, "dotted", ["a.b"], []), metadata)
    client = Client(page("/test-grid-columns"))
    with client:
        grid = SheetGrid(view, [{"id": 1, "a.b": 12}])
    try:
        assert grid.grid.options["suppressFieldDotNotation"] is True
        assert grid.grid.options["rowData"][0]["a.b"] == 12
    finally:
        client.delete()


def test_generated_columns_are_readonly_for_updates_and_inserts(engine):
    from dbvisual.core.introspect import reflect_schema

    metadata = MetaData()
    Table("generated", metadata, Column("id", Integer, primary_key=True),
          Column("value", Integer), Column("double_value", Integer, Computed("value * 2", persisted=True)))
    metadata.create_all(engine)
    metadata = reflect_schema(engine)
    view = build_view(build_queryspec(metadata, "generated", ["value", "double_value"], []), metadata)
    assert "value" in view.writable_fields(True)
    assert "double_value" not in view.editable_fields
    assert "double_value" not in view.writable_fields(True)
