from concurrent.futures import ThreadPoolExecutor

import pytest

from dbvisual.app.database_files import create_database_file
from dbvisual.core.connections import ConnectionConfig, build_engine
from dbvisual.core.introspect import list_tables, reflect_schema


@pytest.mark.parametrize("dialect", ["sqlite", "duckdb"])
def test_new_file_reopens_without_tables_and_is_never_overwritten(tmp_path, dialect):
    def create():
        try:
            return create_database_file(dialect, str(tmp_path), "My practice data")
        except FileExistsError:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: create(), range(2)))
    path = tmp_path / f"My practice data.{dialect}"
    assert set(results) == {path, None}
    assert path.stat().st_size > 0
    engine = build_engine(ConnectionConfig(dialect=dialect, database=str(path)))
    try:
        assert list_tables(reflect_schema(engine)) == []
        with engine.begin() as conn:
            conn.exec_driver_sql("CREATE TABLE example (id INTEGER)")
    finally:
        engine.dispose()
    original = path.read_bytes()
    with pytest.raises(FileExistsError):
        create_database_file(dialect, str(tmp_path), path.name)
    assert path.read_bytes() == original
    assert list(tmp_path.iterdir()) == [path]


def test_file_creation_failure_leaves_no_database(tmp_path, monkeypatch):
    def fail(*args):
        raise OSError("read-only volume")

    monkeypatch.setattr("dbvisual.app.database_files.os.replace", fail)
    with pytest.raises(OSError, match="read-only volume"):
        create_database_file("sqlite", str(tmp_path), "practice")
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(ValueError, match="file name"):
        create_database_file("duckdb", str(tmp_path), "../practice")


def test_moved_saved_database_is_not_recreated(tmp_path):
    from dbvisual.app.sheet_service import config_from_connection

    missing = tmp_path / "moved.db"
    with pytest.raises(ValueError, match="existing database"):
        config_from_connection({"dialect": "sqlite", "database": str(missing)}, None)
    assert not missing.exists()


def test_connection_test_reads_sqlite_catalog(tmp_path):
    from dbvisual.core.connections import test_connection

    path = tmp_path / "sample.db"
    path.write_text("A CSV is not a SQLite database")
    engine = build_engine(ConnectionConfig(dialect="sqlite", database=str(path)))
    try:
        assert not test_connection(engine)
    finally:
        engine.dispose()


def test_native_picker_filters_for_all_languages():
    import re
    import sys

    from dbvisual.app.components.database_picker import _FILTERS
    from dbvisual.i18n import LANGUAGES, catalog

    filters = [
        *_FILTERS.values(),
        *(catalog(lang)["workspace.all_files"] for lang in LANGUAGES),
    ]
    for spec in filters:
        assert re.fullmatch(r"[\w ]+ \(\*\.[\w*]+(?:;\*\.\w+)*\)", spec), spec
    if sys.platform in {"win32", "darwin"}:
        from webview.util import parse_file_type

        for spec in filters:
            parse_file_type(spec)


@pytest.mark.parametrize("dialect", ["auto", "sqlite", "duckdb", "sqlcipher"])
def test_native_picker_returns_original_path_or_cancels(tmp_path, monkeypatch, dialect):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from dbvisual.app.components import database_picker

    path = str(tmp_path / "Mario è qui.db")
    dialog = AsyncMock(side_effect=[(path,), None])
    monkeypatch.setattr(
        database_picker.app.native,
        "main_window",
        SimpleNamespace(create_file_dialog=dialog),
    )
    assert asyncio.run(database_picker.choose_database_file(dialect, path)) == path
    assert asyncio.run(database_picker.choose_database_file(dialect, path)) is None
    assert dialog.call_args.kwargs["directory"] == str(tmp_path)
    assert "All files (*.*)" in dialog.call_args.kwargs["file_types"]


@pytest.mark.parametrize("selection", [None, "Letture è qui.db"])
@pytest.mark.parametrize("connected", [True, False])
def test_picker_result_belongs_to_the_requesting_window(
    monkeypatch, selection, connected
):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from dbvisual.app.components import opening

    client = SimpleNamespace(is_deleted=False, has_socket_connection=True)
    monkeypatch.setattr(
        opening, "ui", SimpleNamespace(context=SimpleNamespace(client=client))
    )
    monkeypatch.setattr(
        opening, "app", SimpleNamespace(native=SimpleNamespace(main_window=True))
    )

    async def choose(*_):
        client.has_socket_connection = connected
        client.is_deleted = not connected
        return selection

    monkeypatch.setattr(opening, "choose_database_file", choose)
    monkeypatch.setattr(opening, "open_path", AsyncMock())
    monkeypatch.setattr(opening, "open_dialog", AsyncMock())
    asyncio.run(opening.browse())
    if not connected:
        opening.open_path.assert_not_awaited()
        opening.open_dialog.assert_not_awaited()
    elif selection:
        opening.open_path.assert_awaited_once_with(selection)
    else:
        opening.open_dialog.assert_awaited_once_with(native=False)
