"""The sample database and its examples (LA-11, LA-14).

The numerical cases open each example the way the application does - the saved
sheet or report, its saved analysis, its formulas - and compare what the
analysis shows with the reference values. The room-treatment case is checked
against ``docs/examples/reverberation-room.json`` without any notebook; the
tonal case runs its notebook in a real kernel.
"""

# ruff: noqa: F811 - the imported fixtures are requested by parameter name
from __future__ import annotations

import asyncio
import json
import math
import sqlite3
import threading
from pathlib import Path

import pytest
from nicegui import core

from dbvisual.app import main as app_main
from dbvisual.app import state as app_state
from dbvisual.app.analysis import session as live
from dbvisual.app.analysis.dataset import Draft
from dbvisual.app.analysis.fields import compute
from dbvisual.app.analysis.persist import saved_analyses
from dbvisual.app.analysis.session import AnalysisSession
from dbvisual.app.analysis.trend import fit
from dbvisual.app.notebook_runtime import close_all, open_runtime, open_saved_source
from dbvisual.app.notebook_store import load_notebook, save_notebook
from dbvisual.app.sheet_service import clear_engine_cache
from dbvisual.demo import install as demo_install
from dbvisual.demo.build import ASSETS, DATABASE_NAME, ROOM_FIXTURE, build
from dbvisual.demo.examples import APPLICATION, ENTRIES, NOTEBOOK
from dbvisual.demo.install import DemoError, install, personal_copy
from dbvisual.notebook.document import PUBLISHED_MIME
from dbvisual.notebook.wire import decode_rows
from tests.test_notebook_app import _texts, _until
from tests.test_ui_pages import user, user_data  # noqa: F401

REFERENCE = json.loads(ROOM_FIXTURE.read_text(encoding="utf-8"))
BANDS = REFERENCE["band_hz"]
OCCUPANCIES = REFERENCE["occupied_fraction"]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def app_loop(monkeypatch):
    monkeypatch.setattr(core, "loop", asyncio.get_running_loop())
    yield
    close_all()
    live.end_all("The test ended.")


@pytest.fixture
def installed(user_data):
    """The sample database set up in a fresh data folder."""
    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    return install(app_state.get_state())


def close(value: float, reference: float) -> bool:
    """The tolerance of the worked example: 1e-8, absolute or relative."""
    return math.isclose(value, reference, rel_tol=1e-8, abs_tol=1e-8)


async def _open(installed, key: str, analysis: str, **params) -> AnalysisSession:
    """Open an example as its page does: saved definition, saved analysis, its view."""
    state = app_state.get_state()
    definition = state.store.get_definition(installed.definitions[key])
    source = open_saved_source(
        state, {"kind": definition["kind"], "definition_id": definition["id"]}
    )
    if params:
        source.params = params
    spec = next(
        a for a in saved_analyses(state, definition["id"]) if a.name == analysis
    )
    source.search, source.column_filters = spec.search, dict(spec.column_filters)
    source.sort = tuple(spec.sort)
    session = AnalysisSession(source, spec)
    await session.refresh()
    assert session.stale_reason == "", session.stale_reason
    assert not session.snapshot.revision.broken, session.snapshot.revision.broken
    return session


# -- the shipped file -----------------------------------------------------------------


def _dump(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


def test_the_shipped_database_is_what_the_builder_writes(tmp_path) -> None:
    shipped = ASSETS / DATABASE_NAME
    assert shipped.is_file(), "run: python -m dbvisual.demo.build"
    rebuilt = build(tmp_path / "again.sqlite")
    assert _dump(rebuilt) == _dump(shipped)
    assert _dump(build(tmp_path / "third.sqlite")) == _dump(rebuilt)  # deterministic
    with pytest.raises(FileExistsError):
        build(rebuilt)  # never writes over a database


def test_tables_have_keys_units_and_enough_rows_to_page() -> None:
    connection = sqlite3.connect(ASSETS / DATABASE_NAME)
    try:
        tables = [
            name
            for (name,) in connection.execute(
                "select name from sqlite_master where type = 'table'"
            )
        ]
        for table in tables:
            columns = connection.execute(f"pragma table_info({table})").fetchall()
            assert any(column[5] for column in columns), f"{table} has no primary key"
        foreign = {
            table: len(
                connection.execute(f"pragma foreign_key_list({table})").fetchall()
            )
            for table in tables
        }
        assert foreign["ac_t20"] == 3 and foreign["rt_surface_band"] == 2
        assert foreign["fi_price"] == 1 and foreign["tn_level"] == 2
        assert connection.execute("pragma foreign_key_check").fetchall() == []
        count = lambda table: connection.execute(  # noqa: E731
            f"select count(*) from {table}"
        ).fetchone()[0]
        assert count("ac_t20") == 648 and count("fi_price") > 400
        assert count("rt_surface_band") == 186 and count("op_spectrum") > 90
        origins = dict(connection.execute("select dataset, origin from demo_dataset"))
        assert origins == {
            "ac": "synthetic", "rt": "workbook", "op": "synthetic",
            "fi": "synthetic", "tn": "synthetic",
        }  # fmt: skip
        # The inputs of the workbook case are the fixture's, value for value.
        initial = REFERENCE["scenarios"]["initial"]["surfaces"]
        stored = connection.execute(
            "select s.element, s.area_m2, group_concat(sb.alpha, ',') from rt_surface s "
            "join rt_surface_band sb using (surface_id) where s.scenario = 'initial' "
            "group by s.surface_id order by s.surface_id"
        ).fetchall()
        assert [
            (e, a, [float(x) for x in alphas.split(",")]) for e, a, alphas in stored
        ] == [(s["element"], s["area_m2"], s["alpha"]) for s in initial]
    finally:
        connection.close()


def test_the_sample_database_travels_with_the_wheel_and_the_frozen_app() -> None:
    import subprocess
    import tomllib

    root = Path(__file__).resolve().parents[1]
    with (root / "pyproject.toml").open("rb") as stream:
        setuptools = tomllib.load(stream)["tool"]["setuptools"]
    assert setuptools["package-data"]["dbvisual.demo"] == ["assets/*.sqlite"]
    # The installed package finds it as a resource, wherever it is installed.
    resource = demo_install.shipped_database()
    assert resource.is_file() and resource.name == DATABASE_NAME
    freeze = (root / "scripts" / "build_desktop.py").read_text(encoding="utf-8")
    assert "DEMO_ASSETS" in freeze and "'dbvisual', 'demo', 'assets'" in freeze
    # The repository ignores database files in general, but not this one.
    if (root / ".git").exists():
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", str(ASSETS / DATABASE_NAME)], cwd=root
        )
        assert ignored.returncode == 1, "the sample database is ignored by git"


# -- opening the sample database --------------------------------------------------------


def test_the_first_use_copies_and_registers_and_later_uses_change_nothing(
    installed, user_data
) -> None:
    state = app_state.get_state()
    path = personal_copy()

    assert installed.created and path.is_file() and path.parent == user_data / "demo"
    connection = state.store.get_connection(installed.connection_id)
    assert (connection["name"], connection["dialect"]) == ("DBVisual Demo", "sqlite")
    assert Path(connection["database"]) == path
    assert {entry.open_key for entry in ENTRIES} <= set(installed.definitions)
    assert {entry.data_key for entry in ENTRIES} <= set(installed.definitions)
    for entry in ENTRIES:
        if entry.analysis:
            assert entry.analysis in installed.analyses[entry.open_key], entry.title
    app_id = state.store.get_or_create_application(APPLICATION)
    assert len(state.store.list_definitions(app_id)) == 13
    assert load_notebook(NOTEBOOK).source == {
        "kind": "report",
        "definition_id": installed.definitions["tn_report"],
    }

    # The user edits the data, an analysis and the notebook; then opens it again.
    edited = sqlite3.connect(path)
    edited.execute("update ac_room set name = 'My lecture room' where room_id = 1")
    edited.commit()
    edited.close()
    notebook = load_notebook(NOTEBOOK)
    notebook.cells[1].source = "# my change"
    save_notebook(NOTEBOOK, notebook)

    again = install(state)

    assert not again.created
    assert again.connection_id == installed.connection_id
    assert again.definitions == installed.definitions
    assert len(state.store.list_connections()) == 1
    assert len(state.store.list_definitions(app_id)) == 13
    check = sqlite3.connect(path)
    assert check.execute("select name from ac_room where room_id = 1").fetchone() == (
        "My lecture room",
    )
    check.close()
    assert load_notebook(NOTEBOOK).cells[1].source == "# my change"
    # The file of the installation still holds the original name.
    shipped = sqlite3.connect(ASSETS / DATABASE_NAME)
    assert shipped.execute("select name from ac_room where room_id = 1").fetchone() == (
        "Lecture room A",
    )
    shipped.close()


def test_setup_in_a_folder_with_spaces_and_accents_from_a_read_only_install(
    tmp_path, monkeypatch
) -> None:
    data = tmp_path / "Dati utente è ß 数据"
    data.mkdir()
    for module in (
        "app.app_settings",
        "meta.attachments",
        "meta.secrets",
        "meta.store",
    ):
        monkeypatch.setattr(
            f"dbvisual.{module}.user_data_dir", lambda *_a, **_k: str(data)
        )
    monkeypatch.setattr(app_state, "_state", None)
    # The installation folder cannot be written: the shipped file is read-only.
    shipped = tmp_path / "Program Files" / DATABASE_NAME
    shipped.parent.mkdir()
    shipped.write_bytes((ASSETS / DATABASE_NAME).read_bytes())
    shipped.chmod(0o444)
    monkeypatch.setattr(demo_install, "shipped_database", lambda: shipped)
    app_main.bootstrap(data / "meta.db", use_keyring=False, data_dir=data)
    try:
        done = install(app_state.get_state())
        assert done.created and done.path == data / "demo" / DATABASE_NAME
        copy = sqlite3.connect(done.path)
        copy.execute("update ac_room set volume_m3 = 181 where room_id = 1")  # writable
        copy.commit()
        copy.close()
        assert shipped.read_bytes() == (ASSETS / DATABASE_NAME).read_bytes()
    finally:
        shipped.chmod(0o666)
        clear_engine_cache()


def test_two_clicks_at_once_make_one_copy_and_one_registration(user_data) -> None:
    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    state = app_state.get_state()
    results: list = []

    def click() -> None:
        try:
            results.append(install(state))
        except Exception as exc:  # noqa: BLE001 - the assertion reports it
            results.append(exc)

    threads = [threading.Thread(target=click) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert all(not isinstance(r, Exception) for r in results), results
    assert sum(r.created for r in results) == 1
    assert len({r.connection_id for r in results}) == 1
    assert len(state.store.list_connections()) == 1
    assert len({json.dumps(r.definitions, sort_keys=True) for r in results}) == 1
    assert [p.name for p in personal_copy().parent.glob("*.sqlite*")] == [DATABASE_NAME]


def test_an_interrupted_setup_is_completed_without_touching_existing_work(
    user_data, monkeypatch
) -> None:
    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    state = app_state.get_state()
    # The first attempt stops after the copy and the connection: no definitions.
    monkeypatch.setattr(
        demo_install,
        "definitions",
        lambda *_a: (_ for _ in ()).throw(OSError("stopped")),
    )
    with pytest.raises(DemoError, match="could not be set up: stopped"):
        install(state)
    path = personal_copy()
    assert path.is_file() and len(state.store.list_connections()) == 1
    # A half-written copy from a crash is not mistaken for the database.
    (path.parent / (DATABASE_NAME + ".part")).write_bytes(b"partial")
    edited = sqlite3.connect(path)
    edited.execute("update ac_room set name = 'Kept' where room_id = 2")
    edited.commit()
    edited.close()
    monkeypatch.undo()
    for module in (
        "app.app_settings",
        "meta.attachments",
        "meta.secrets",
        "meta.store",
    ):
        monkeypatch.setattr(
            f"dbvisual.{module}.user_data_dir", lambda *_a, **_k: str(user_data)
        )

    done = install(state)

    assert not done.created and len(done.definitions) == 13
    assert len(state.store.list_connections()) == 1
    check = sqlite3.connect(path)
    assert check.execute("select name from ac_room where room_id = 2").fetchone() == (
        "Kept",
    )
    check.close()

    monkeypatch.setattr(demo_install, "shipped_database", lambda: user_data / "missing")
    clear_engine_cache()  # Windows keeps an open database file from being removed
    path.unlink()
    with pytest.raises(DemoError, match="missing from this installation"):
        install(state)


@pytest.mark.anyio
async def test_the_sample_database_is_the_last_entry_of_the_side_menu(
    user, user_data
) -> None:
    from nicegui import ui

    app_main.bootstrap(user_data / "meta.db", use_keyring=False, data_dir=user_data)
    # It is not an everyday action of the Connections page.
    await user.open("/connections")
    await user.should_see("New connection")
    await user.should_not_see("Open sample database")
    # It is in the menu of every page, after the pages themselves.
    for page in ("/connections", "/sheets", "/about"):
        await user.open(page)
        labels = [e.text for e in user.find(kind=ui.button).elements if e.text]
        assert "Sample database" in labels, (page, labels)

    user.find("Sample database").click()
    # The setup runs in a worker thread; the chooser opens when it is done.
    await user.should_see("Your own copy of DBVisual_Demo.sqlite", retries=100)
    for entry in ENTRIES:
        await user.should_see(entry.title)
    assert personal_copy().is_file()
    state = app_state.get_state()
    assert [c["name"] for c in state.store.list_connections()] == ["DBVisual Demo"]


# -- room treatment: the workbook case, without a notebook --------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("scenario", ["initial", "treated"])
async def test_the_prediction_reproduces_every_reference_value(
    app_loop, installed, scenario
) -> None:
    reference = REFERENCE["scenarios"][scenario]["reference"]
    checked = 0
    for index, fraction in enumerate(OCCUPANCIES):
        session = await _open(
            installed, "rt_report", "T60 and targets", occupied_fraction=fraction
        )
        revision = session.snapshot.revision
        assert not revision.broken and revision.stable_keys
        rows = [r for r in revision.rows if r["scenario"] == scenario]
        assert [r["centre_hz"] for r in rows] == BANDS
        for band, row in enumerate(rows):
            expected = {
                "surface_total_m2": reference["surface_total_m2"],
                "fixed_absorption_m2": reference["fixed_absorption_m2"][band],
                "mobile_absorption_m2": reference["mobile_absorption_m2"][index][band],
                "total_absorption_m2": reference["total_absorption_m2"][index][band],
                "t60_s": reference["t60_s"][index][band],
                "target_summary_s": reference["target_summary_s"][band],
                "target_s": reference["target_for_differences_s"][band],
                "t60_minus_target_s": reference["t60_minus_target_s"][index][band],
                "mean_alpha": reference["mean_alpha"][band],
                "room_constant_m2": reference["room_constant_m2"][band],
            }
            if band < 2:  # the workbook's own diagnostic, first two bands
                expected["workbook_s_times_a"] = reference[
                    "historical_s_times_alpha_first_two_bands"
                ][index][band]
            for name, value in expected.items():
                assert close(row[name], value), (scenario, fraction, BANDS[band], name)
                checked += 1
        session.end()
    assert checked == 5 * (6 * 10 + 2)

    # The table of the worked example: fully occupied room, 500 Hz.
    full = await _open(installed, "rt_report", "T60 and targets", occupied_fraction=1)
    row = next(
        r for r in full.snapshot.revision.rows
        if r["scenario"] == scenario and r["centre_hz"] == 500
    )  # fmt: skip
    table = {
        "initial": (11.284, 17.5, 28.784, 1.38966),
        "treated": (62.087, 17.5, 79.587, 0.502595),
    }
    fixed, mobile, total, t60 = table[scenario]
    assert round(row["fixed_absorption_m2"], 3) == fixed
    assert round(row["mobile_absorption_m2"], 3) == mobile
    assert round(row["total_absorption_m2"], 3) == total
    assert f"{row['t60_s']:.6g}" == f"{t60:.6g}"
    # Both target curves are plotted and named, for both scenarios.
    names = {str(s.get("name")) for s in full.snapshot.plot.option["series"]}
    assert any("Target (difference table)" in n for n in names), names
    assert any("Target (summary)" in n for n in names), names


@pytest.mark.anyio
@pytest.mark.parametrize("scenario", ["initial", "treated"])
async def test_levels_at_distance_and_the_calibration_match_the_reference(
    app_loop, installed, scenario
) -> None:
    reference = REFERENCE["scenarios"][scenario]["reference"]
    session = await _open(installed, "rt_distance", "Level and distance at 500 Hz")
    session.source.column_filters = {}  # every band, to check the whole array
    await session.touch()
    rows = [r for r in session.snapshot.revision.rows if r["scenario"] == scenario]
    assert len(rows) == 5 * 6
    for row in rows:
        distance = REFERENCE["distances_m"].index(row["distance_m"])
        band = BANDS.index(row["centre_hz"])
        assert close(
            row["level_db"], reference["sound_pressure_level_db"][distance][band]
        )
        if row["centre_hz"] == 500:
            assert close(
                row["doubling_reference_db"],
                reference["doubling_reference_500hz_db"][distance],
            )
    # The saved view of the example shows the 500 Hz band only.
    saved = await _open(installed, "rt_distance", "Level and distance at 500 Hz")
    assert {r["centre_hz"] for r in saved.snapshot.revision.rows} == {500}
    assert saved.snapshot.revision.count == 10

    calibration = await _open(installed, "rt_calibration", "Pressure and power")
    (row,) = calibration.snapshot.revision.rows
    assert close(row["pressure_pa"], reference["calibration_pressure_pa"])
    assert close(row["power_w"], reference["calibration_power_w"])
    assert close(row["power_level_db"], reference["calibration_power_level_db"])
    assert f"{row['pressure_pa']:.9f}" == "0.632455532"
    assert f"{row['power_level_db']:.9f}" == "100.927206447"


@pytest.mark.anyio
async def test_editing_one_coefficient_moves_one_band_and_discard_restores_it(
    app_loop, installed
) -> None:
    session = await _open(installed, "rt_sheet", "Fixed absorption by band")
    source = session.source

    def fixed() -> dict[tuple[str, float], float]:
        return {
            (g.key[0], g.key[1]): float(g.summaries[0].sum)
            for g in session.snapshot.statistics
            if g.key  # the first entry is the whole scope
        }

    before = fixed()
    for scenario in ("initial", "treated"):
        reference = REFERENCE["scenarios"][scenario]["reference"]["fixed_absorption_m2"]
        for band, value in zip(BANDS, reference, strict=True):
            assert close(before[(scenario, band)], value), (scenario, band)
    chart_before = {(p["series"], p["x"]): p["y"] for p in session.snapshot.plot.table}

    # An unsaved edit: the first surface of the initial room, 500 Hz, +0.10.
    row = next(
        r for r in session.snapshot.revision.rows
        if r["rt_surface_scenario"] == "initial" and r["rt_band_centre_hz"] == 500
    )  # fmt: skip
    key = json.dumps([row["surface_id"], row["band_id"]], separators=(",", ":"))
    area = row["rt_surface_area_m2"]
    source.draft = lambda: Draft(updated={key: {"alpha": row["alpha"] + 0.10}})
    await session.touch()

    after = fixed()
    assert session.snapshot.revision.preview
    assert close(after[("initial", 500)] - before[("initial", 500)], 0.10 * area)
    for group, value in before.items():
        if group != ("initial", 500):
            assert after[group] == value, group  # other bands and the other room
    changed = {
        point: y
        for (point, y) in (
            ((p["series"], p["x"]), p["y"]) for p in session.snapshot.plot.table
        )
        if chart_before[point] != y
    }
    assert len(changed) == 1  # one bar of the linked chart moved
    # Nothing was written by the preview.
    stored = sqlite3.connect(personal_copy())
    assert stored.execute(
        "select alpha from rt_surface_band where surface_id = ? and band_id = ?",
        (row["surface_id"], row["band_id"]),
    ).fetchone() == (row["alpha"],)
    stored.close()

    source.draft = Draft  # discard
    await session.touch()
    assert fixed() == before and not session.snapshot.revision.preview
    assert {
        (p["series"], p["x"]): p["y"] for p in session.snapshot.plot.table
    } == chart_before


@pytest.mark.anyio
async def test_a_saved_coefficient_reaches_the_prediction(app_loop, installed) -> None:
    session = await _open(
        installed, "rt_report", "T60 and targets", occupied_fraction=1
    )

    def t60() -> float:
        return next(
            r["t60_s"] for r in session.snapshot.revision.rows
            if r["scenario"] == "initial" and r["centre_hz"] == 500
        )  # fmt: skip

    assert f"{t60():.6g}" == "1.38966"
    database = sqlite3.connect(personal_copy())
    surface, area, alpha = database.execute(
        "select s.surface_id, s.area_m2, sb.alpha from rt_surface s join rt_surface_band "
        "sb using (surface_id) where s.scenario = 'initial' and sb.band_id = 3 limit 1"
    ).fetchone()
    database.execute(
        "update rt_surface_band set alpha = ? where surface_id = ? and band_id = 3",
        (alpha + 0.10, surface),
    )
    database.commit()
    await session.refresh()
    assert close(t60(), 0.16 * 250 / (28.784 + 0.10 * area))

    database.execute(
        "update rt_surface_band set alpha = ? where surface_id = ? and band_id = 3",
        (alpha, surface),
    )
    database.commit()
    database.close()
    await session.refresh()
    assert f"{t60():.6g}" == "1.38966"


# -- measured T20 ---------------------------------------------------------------------------


@pytest.mark.anyio
async def test_replicates_give_a_mean_and_a_sample_deviation(
    app_loop, installed
) -> None:
    session = await _open(installed, "ac_sheet", "Mean T20 by band")
    revision = session.snapshot.revision
    assert revision.count == 108  # one position: 2 treatments x 18 bands x 3
    group = next(
        g for g in session.snapshot.statistics if g.key == ("Before treatment", 1000)
    )
    summary = group.summaries[0]
    assert summary.valid == 3 and float(summary.mean) == pytest.approx(0.84, abs=1e-12)
    assert float(summary.sd) == pytest.approx(0.04, abs=1e-12)
    point = next(
        p for p in session.snapshot.plot.table
        if p["x"] == 1000 and "Before" in p["series"]
    )  # fmt: skip
    assert point["y"] == pytest.approx(0.84) and point["n"] == 3
    assert point["lower"] == pytest.approx(0.80) and point["upper"] == pytest.approx(
        0.88
    )
    option = session.snapshot.plot.option
    assert option["xAxis"]["type"] == "log"  # third-octave bands on a log axis
    assert any(
        "sample standard deviation" in note for note in session.snapshot.plot.notes
    )

    # One replicate per band: a single value has no sample deviation, so no bar.
    single = await _open(installed, "ac_sheet", "One replicate: no error bar")
    assert single.snapshot.revision.count == 36
    points = single.snapshot.plot.table
    assert points and all(p["n"] == 1 for p in points)
    assert all(p["lower"] is None and p["upper"] is None for p in points)
    assert any(
        "single" in n or "one value" in n or "n = 1" in n
        for n in single.snapshot.plot.notes
    ), single.snapshot.plot.notes


# -- optics ------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_transmittance_its_sensitivity_and_the_calibration_line(
    app_loop, installed
) -> None:
    session = await _open(installed, "op_sheet", "Transmittance")
    revision = session.snapshot.revision
    first = next(r for r in revision.rows if r["spectrum_id"] == 1)
    assert (first["incident_mw"], first["transmitted_mw"]) == (10, 5)
    assert first["transmittance_pct"] == 50

    # Vary an input, as saved with the analysis: 20 mW incident gives 25 %.
    settings = session.analysis.sensitivity
    assert settings.baseline_key == "[1]" and (settings.lower, settings.upper) == (
        10,
        20,
    )
    varied = compute(
        [{**first, "incident_mw": 20}], session.analysis.formulas, list(revision.fields)
    )
    assert varied.rows[0]["transmittance_pct"] == 25

    # The blocked beam: no incident power, so the ratio is not a number.
    blocked = next(i for i, r in enumerate(revision.rows) if r["incident_mw"] == 0)
    assert revision.rows[blocked]["transmittance_pct"] is None
    assert revision.invalid["transmittance_pct"] == {blocked: "Division by zero."}
    assert len({p["series"] for p in session.snapshot.plot.table}) == 3  # overlaid

    line = await _open(installed, "op_report", "Linear calibration")
    points = line.snapshot.plot.table
    trend = fit("linear", [(p["x"], p["y"]) for p in points])
    assert trend.ok and trend.n == 6
    assert trend.coefficients[1] == pytest.approx(0.25, abs=1e-12)  # slope
    assert trend.coefficients[0] == pytest.approx(0.02, abs=1e-12)
    assert trend.r2 == pytest.approx(1.0, abs=1e-12)
    # Uncertainty on both axes, and the label pinned to Standard 3 by its key.
    assert all(p["upper"] - p["y"] == pytest.approx(0.01) for p in points)
    text = json.dumps(line.snapshot.plot.option, default=str)
    assert "Standard 3" in text and "Standard 4" not in text
    assert any(
        "concentration_u_mg_l" in n or "X" in n for n in line.snapshot.plot.notes
    )


# -- portfolio ---------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_allocation_uses_the_latest_price_and_marks_a_missing_one(
    app_loop, installed
) -> None:
    session = await _open(installed, "fi_report", "Allocation")
    rows = {r["instrument"]: r for r in session.snapshot.revision.rows}

    # 17 January 2026 is a Saturday: the price in force is Friday's.
    assert set(rows) == {"Alpen Bond 2030", "Nordwind Equity", "Tiber Note"}
    assert rows["Alpen Bond 2030"]["price_date"] == "2026-01-16"
    assert rows["Alpen Bond 2030"]["value_eur"] == 30
    assert rows["Nordwind Equity"]["value_eur"] == 70
    assert rows["Tiber Note"]["price_eur"] is None  # no price yet
    assert rows["Tiber Note"]["value_eur"] is None  # missing, not zero
    summary = session.snapshot.statistics[0].summaries[0]
    assert (summary.valid, summary.missing, float(summary.sum)) == (2, 1, 100.0)
    slices = {p["x"]: p["y"] for p in session.snapshot.plot.table}
    assert slices == {"Alpen Bond 2030": 30, "Nordwind Equity": 70}
    text = json.dumps(session.snapshot.plot.option, default=str)
    assert "30.0%" in text and "70.0%" in text
    assert "No value, so not drawn: Tiber Note." in session.snapshot.plot.notes

    # A later date: other holdings and prices are in force.
    later = await _open(
        installed, "fi_report", "Allocation", valuation_date="2026-04-10"
    )
    held = {r["instrument"]: r["quantity"] for r in later.snapshot.revision.rows}
    assert held == {
        "Alpen Bond 2030": 6, "Nordwind Equity": 9, "Solaris Fund": 4, "Tiber Note": 5,
    }  # fmt: skip
    assert all(r["value_eur"] is not None for r in later.snapshot.revision.rows)

    history = await _open(installed, "fi_history", "Price and moving average")
    points = [p for p in history.snapshot.plot.table if p["series"] == "Price"]
    assert len(points) > 100 and points[0]["x"] < points[-1]["x"]
    names = [str(s.get("name")) for s in history.snapshot.plot.option["series"]]
    assert names == ["Price", "Price trend"], names
    note = next(n for n in history.snapshot.plot.notes if n.startswith("Price trend"))
    assert "20" in note and "average" in note.lower(), note
    smoothed = history.snapshot.plot.option["series"][1]["data"]
    assert len(smoothed) == len(points) - 19  # it starts on the 20th observation
    labelled = json.dumps(history.snapshot.plot.option, default=str)
    assert f"{points[-1]['y']:.2f}" in labelled  # the last value carries a label


# -- tonal component: the notebook, in a real kernel ------------------------------------------


def _published(cell) -> list[dict]:
    payload = next(
        o["data"][PUBLISHED_MIME]
        for o in cell.outputs
        if PUBLISHED_MIME in o.get("data", {})
    )
    return decode_rows(payload["fields"], payload["rows"])


@pytest.mark.anyio
async def test_the_tonal_notebook_marks_the_candidate_and_only_it(
    app_loop, installed
) -> None:
    notebook = load_notebook(NOTEBOOK)
    assert all(c.outputs == [] and c.execution_count is None for c in notebook.cells)
    runtime = open_runtime(app_state.get_state(), NOTEBOOK, notebook)
    intro, read, screen, publish, _outro = notebook.cells
    assert "screening aid" in intro.source and "No penalty" in intro.source

    async def run_all() -> None:
        await runtime.run_cells([c.id for c in notebook.cells])
        await _until(
            lambda: runtime.state in ("idle", "dead") and not runtime.running_cell
        )
        assert runtime.state == "idle", runtime.problem
        assert not any(
            o["output_type"] == "error" for c in notebook.cells for o in c.outputs
        )

    # From a clean kernel: measurement 1 has the tone.
    await run_all()
    assert "1 Fan A: tone at 1 kHz" in _texts(read)
    assert "All filtered rows · 93 rows" in _texts(read)  # 3 spectra x 31 bands
    assert "1 candidate band(s), 2 band(s) not evaluable" in _texts(screen)
    assert "1000 Hz: +6.0 dB and +5.0 dB" in _texts(screen)
    result = _published(publish)
    assert [r["centre_hz"] for r in result] == sorted(r["centre_hz"] for r in result)
    assert len(result) == 31  # the whole catalogue, in order of frequency
    by_band = {r["centre_hz"]: r for r in result}
    assert (
        by_band[1000]["outcome"] == "candidate" and by_band[1000]["candidate_db"] == 51
    )
    assert (by_band[1000]["above_lower_db"], by_band[1000]["above_upper_db"]) == (
        6.0,
        5.0,
    )
    assert by_band[800]["outcome"] == "no" and by_band[1250]["outcome"] == "no"
    assert by_band[20]["outcome"] == by_band[20000]["outcome"] == "not evaluable"
    assert [r["outcome"] for r in result].count("candidate") == 1

    # 50.9 dB instead of 51 dB: 4.9 dB above the upper neighbour, no candidate.
    screen.source = screen.source.replace("MEASUREMENT = 1", "MEASUREMENT = 2")
    await run_all()
    assert "0 candidate band(s)" in _texts(screen)
    below = {r["centre_hz"]: r for r in _published(publish)}[1000]
    assert (below["above_lower_db"], below["above_upper_db"]) == (5.9, 4.9)
    assert below["outcome"] == "no" and below["candidate_db"] is None

    # A neighbour that was not measured: not evaluable, on both sides of the gap.
    screen.source = screen.source.replace("MEASUREMENT = 2", "MEASUREMENT = 3")
    await run_all()
    gap = {r["centre_hz"]: r for r in _published(publish)}
    assert gap[1250]["outcome"] == "not measured" and gap[1250]["level_db"] is None
    assert gap[1000]["outcome"] == gap[1600]["outcome"] == "not evaluable"
    assert "0 candidate band(s), 4 band(s) not evaluable" in _texts(screen)

    # The data changes: the cell that read it is stale; a rerun finds the tone.
    assert not runtime.is_stale(read.id)
    database = sqlite3.connect(personal_copy())
    database.execute("insert into tn_level values (3, 19, 46.0)")  # 1.25 kHz measured
    database.commit()
    database.close()
    (session,) = [
        s for s in live.live_sessions() if s.source.title == "Third-octave spectra"
    ]
    await session.refresh()
    assert runtime.is_stale(read.id) and not runtime.is_stale(screen.id)
    await run_all()
    assert "1 candidate band(s), 2 band(s) not evaluable" in _texts(screen)
    assert not runtime.is_stale(read.id)
    # The room-treatment tables were not involved: this example has its own data.
    assert "rt_" not in "".join(c.source for c in notebook.cells)
