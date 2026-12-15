"""ACUSTICA input validation and scoped reads."""

import pytest
import sqlalchemy as sa

from editions.acustica.worksheet import _input_value, _related_rows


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
