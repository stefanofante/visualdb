"""A damaged settings file is set aside and never blocks startup."""

from __future__ import annotations


import pytest

from dbvisual.app import state as app_state
from dbvisual.app.app_settings import get_startup_mode, load_settings, set_setting


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(app_state, "_state", None)
    return app_state.init_state(
        tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path
    )


def _sheet(connection_id: int, **spec) -> dict:
    return {
        "connection_id": connection_id,
        "spec": {"main_table": "orders", **spec},
    }


# -- M11: a damaged settings file does not block startup ----------------------


def test_truncated_settings_file_is_set_aside(tmp_path) -> None:
    set_setting("startup_mode", "web", tmp_path)
    path = tmp_path / "settings.json"
    path.write_text('{"startup_mode": "we', encoding="utf-8")  # truncated write

    assert load_settings(tmp_path) == {}
    assert get_startup_mode(tmp_path) == "desktop"
    backups = list(tmp_path.glob("settings.json.corrupt-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == '{"startup_mode": "we'
    # The application can write settings again afterwards.
    set_setting("startup_mode", "web", tmp_path)
    assert get_startup_mode(tmp_path) == "web"

    path.write_text("[1, 2]", encoding="utf-8")  # valid JSON, wrong shape
    assert load_settings(tmp_path) == {}


def test_cli_reads_saved_mode_only_without_explicit_mode(monkeypatch) -> None:
    from dbvisual.app import cli

    calls = []
    monkeypatch.setattr("dbvisual.app.main.run", lambda **kw: calls.append(kw))

    def unreadable():
        raise AssertionError("the saved mode must not be read")

    monkeypatch.setattr(cli, "get_startup_mode", unreadable)
    monkeypatch.setattr("sys.argv", ["dbvisual", "--mode", "web", "--port", "9001"])
    cli.main()
    assert calls == [{"mode": "web", "host": "127.0.0.1", "port": 9001}]

    monkeypatch.setattr(cli, "get_startup_mode", lambda: "desktop")
    monkeypatch.setattr("sys.argv", ["dbvisual"])
    cli.main()
    assert calls[-1]["mode"] == "desktop"
