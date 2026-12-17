"""ACUSTICA input validation and scoped reads."""

import sqlite3
from contextlib import closing

import pytest
import sqlalchemy as sa

from dbvisual.i18n import LANGUAGES, catalog, t
from editions.acustica import prediction
from editions.acustica.localization import definition_name, label
from editions.acustica.worksheet import _input_value, _related_rows


@pytest.mark.parametrize("language", LANGUAGES)
def test_model_help_and_names_use_the_selected_language(language):
    messages = catalog(language)
    key = "acustica.rt_scenario"
    stored_name = definition_name(key)
    assert label(stored_name).render(language) == messages[key]
    assert "ISO 12354-1:2017" in messages["acustica.model_references"]
    assert "DBVisual ACUSTICA" in messages["acustica.already_running"]
    assert "SQL" in messages["acustica.incomplete_migration"]


def test_incomplete_prediction_update_rolls_back_and_can_be_retried(tmp_path, monkeypatch):
    database = tmp_path / "existing.sqlite"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE measurements (value INTEGER)")
        db.execute("INSERT INTO measurements VALUES (17)")

    monkeypatch.setattr(prediction, "__file__", str(tmp_path / "prediction.py"))
    script = tmp_path / "prediction_r2.sql"
    increment = "UPDATE measurements SET value = value + 1;\n"
    script.write_text(increment + "CREATE TABLE missing (", encoding="utf-8")
    with pytest.raises(RuntimeError) as error:
        prediction.migrate_legacy_database(database)
    assert str(error.value) == str(t("acustica.incomplete_migration"))
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT value FROM measurements").fetchall() == [(17,)]

    script.write_text(increment, encoding="utf-8")
    prediction.migrate_legacy_database(database)
    prediction.migrate_legacy_database(database)
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT value FROM measurements").fetchall() == [(18,)]


def test_numeric_inputs_do_not_silently_change_user_values():
    assert _input_value("0", bool) is False
    assert _input_value("0,35", float) == 0.35
    assert _input_value("2.0", int) == 2
    assert _input_value("", int) is None
    for raw, kind in [(2.5, int), ("maybe", bool), ("NaN", float), ("1e999", float),
                      ("1e-999", float), (2**63, int), ("inf", int)]:
        with pytest.raises(ValueError):
            _input_value(raw, kind)


def test_select_only_bands_of_requested_scenario():
    engine = sa.create_engine("sqlite://")
    meta = sa.MetaData()
    surfaces = sa.Table("rt_surface", meta, sa.Column("surface_id", sa.Integer, primary_key=True),
                        sa.Column("scenario", sa.String))
    bands = sa.Table("rt_surface_band", meta, sa.Column("surface_id", sa.Integer),
                     sa.Column("alpha", sa.Float))
    meta.create_all(engine)
    with engine.begin() as conn:
        conn.execute(surfaces.insert(), [dict(surface_id=1, scenario="A"), dict(surface_id=2, scenario="B")])
        conn.execute(bands.insert(), [dict(surface_id=1, alpha=.1), dict(surface_id=2, alpha=.9)])
    assert _related_rows(engine, bands, "surface_id", surfaces, "surface_id", "scenario", "B") == [
        dict(surface_id=2, alpha=.9)
    ]
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE VIEW bands_view AS SELECT * FROM rt_surface_band")
    assert _related_rows(engine, "bands_view", "surface_id", surfaces, "surface_id", "scenario", "A") == [
        dict(surface_id=1, alpha=.1)
    ]
    engine.dispose()


def test_first_open_preserves_existing_scratch_files_and_concurrent_data(tmp_path, monkeypatch):
    from editions.acustica import workbooks as wb

    book = wb.BOOKS[0]
    existing = tmp_path / (book.key + ".tmp")
    existing.write_bytes(b"personal")
    (tmp_path / "ACUSTICA.sqlite").touch()
    target = tmp_path / (book.key + ".sqlite")

    def fail(_book, _groups, _source, staging, _archive):
        staging.write_bytes(b"incomplete")
        raise RuntimeError("interruption")

    monkeypatch.setattr(wb, "materialize", fail)
    with pytest.raises(RuntimeError, match="interruption"):
        wb.install_book(book, [], tmp_path)
    assert existing.read_bytes() == b"personal"
    assert set(tmp_path.iterdir()) == {existing, tmp_path / "ACUSTICA.sqlite"}

    def concurrent(_book, _groups, _source, staging, _archive):
        staging.write_bytes(b"initial")
        target.write_bytes(b"already edited")

    monkeypatch.setattr(wb, "materialize", concurrent)
    assert wb.install_book(book, [], tmp_path).read_bytes() == b"already edited"
    assert existing.read_bytes() == b"personal"
