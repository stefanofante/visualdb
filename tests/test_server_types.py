"""Real server column types exercise guards, sheet saves, and Excel snapshots."""

import os
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy import create_engine

from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.sheet_service import apply_batch, build_operations, build_view
from dbvisual.app.snapshot_service import write_xlsx_snapshot
from dbvisual.core.crud import ConflictError, delete_record, update_record
from dbvisual.core.introspect import reflect_schema


@pytest.mark.parametrize("dialect,variable", [("postgresql", "DBVISUAL_TEST_POSTGRES_URL"),
                                              ("mysql", "DBVISUAL_TEST_MYSQL_URL")])
def test_server_types_roundtrip_guards_and_excel(tmp_path, dialect, variable):
    url = os.environ.get(variable)
    if not url:
        pytest.skip(f"{variable} is not set")
    engine = create_engine(url)
    name = "dbv_types_" + uuid4().hex[:12]
    created = False
    try:
        with engine.begin() as conn:
            if dialect == "postgresql":
                conn.exec_driver_sql(f"CREATE TABLE {name}(id INTEGER PRIMARY KEY, note TEXT, approximate REAL, payload JSON, stamp TIMESTAMPTZ, wall_time TIMETZ, identifier UUID, values_array INTEGER[], raw BYTEA, location POINT)")
                created = True
                conn.exec_driver_sql(f"INSERT INTO {name} VALUES (1, 'before', 0.1, '{{\"a\":1}}', '2026-12-02 10:30:00+02', '10:30:00+02', '00000000-0000-0000-0000-000000000001', ARRAY[1,2], decode('0001','hex'), '(1,2)')")
            else:
                conn.exec_driver_sql(f"CREATE TABLE {name}(id INTEGER PRIMARY KEY, note VARCHAR(40), approximate FLOAT, payload JSON, stamp TIMESTAMP NULL)")
                created = True
                conn.exec_driver_sql(f"INSERT INTO {name} VALUES (1, 'before', 0.1, '{{\"a\":1}}', '2026-12-02 10:30:00')")
        metadata = reflect_schema(engine)
        table = metadata.tables[name]

        def loaded():
            with engine.connect() as conn:
                return dict(conn.execute(table.select()).mappings().one())

        original = loaded()
        assert update_record(engine, table, {"id": 1}, {"note": "form"}, original) == 1
        current = loaded()
        spec = build_queryspec(metadata, name, list(table.c.keys()), [])
        view = build_view(spec, metadata)
        apply_batch(engine, build_operations(view, table, inserts=[],
                    updates=[{**current, "note": "sheet"}], deletes=[], update_originals=[current]))
        assert loaded()["note"] == "sheet"
        path = write_xlsx_snapshot("Server types", list(original), [original], dir_override=tmp_path)
        workbook = load_workbook(path)
        exported = dict(zip(original, [cell.value for cell in workbook.active[2]]))
        if dialect == "postgresql":
            assert exported["stamp"] == original["stamp"].isoformat()
            assert exported["wall_time"] == original["wall_time"].isoformat()
            assert exported["identifier"] == str(original["identifier"])
        workbook.close()
        stale = loaded()
        with engine.begin() as conn:
            conn.exec_driver_sql(f"UPDATE {name} SET approximate = 0.2")
        with pytest.raises(ConflictError):
            update_record(engine, table, {"id": 1}, {"note": "stale"}, stale)
        assert delete_record(engine, table, {"id": 1}, loaded()) == 1
    finally:
        if created:
            with engine.begin() as conn:
                conn.exec_driver_sql(f"DROP TABLE {name}")
        engine.dispose()
