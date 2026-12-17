"""Local startup modes, port selection, and missing native dependencies."""

import importlib.util
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from dbvisual.app import cli, main


@pytest.fixture
def launched(monkeypatch):
    monkeypatch.setattr(main, "bootstrap", Mock())
    monkeypatch.setattr(main, "app", SimpleNamespace(
        on_shutdown=Mock(), user_middleware=[], add_middleware=Mock()
    ))
    launch = Mock()
    monkeypatch.setattr(main.ui, "run", launch)
    original = importlib.util.find_spec
    monkeypatch.setattr(importlib.util, "find_spec",
                        lambda name, *a: object() if name == "webview" else original(name, *a))
    return launch


def test_desktop_chooses_a_free_port_by_default(launched):
    main.run(mode="desktop")
    assert launched.call_args.kwargs["port"] is None
    assert launched.call_args.kwargs["native"] is True


@pytest.mark.parametrize("mode", ["desktop", "web"])
@pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.1", "::"])
def test_every_mode_rejects_non_loopback_hosts(launched, mode, host):
    with pytest.raises(ValueError, match="loopback"):
        main.run(mode=mode, host=host)
    launched.assert_not_called()


@pytest.mark.parametrize("mode", ["desktop", "web"])
def test_explicit_port_is_preserved(launched, mode):
    main.run(mode=mode, port=9001)
    assert launched.call_args.kwargs["port"] == 9001


def test_web_default_port(launched):
    main.run(mode="web")
    assert launched.call_args.kwargs["port"] == 8080


def test_cli_leaves_unspecified_port_unset(monkeypatch):
    launch = Mock()
    monkeypatch.setattr(main, "run", launch)
    monkeypatch.setattr(sys, "argv", ["dbvisual", "--mode", "desktop"])
    cli.main()
    assert launch.call_args.kwargs["port"] is None


def test_missing_pywebview_warns_and_launches_web(launched, monkeypatch, capsys):
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: None)
    main.run(mode="desktop")
    assert not launched.call_args.kwargs.get("native", False)
    assert launched.call_args.kwargs["port"] == 8080
    assert "pywebview" in capsys.readouterr().err


@pytest.mark.parametrize("mode", ["web", "desktop"])
def test_unattended_launch_never_opens_a_personal_browser(launched, monkeypatch, mode):
    # A missing desktop dependency can also select web mode.
    monkeypatch.setattr(importlib.util, "find_spec", lambda _: None)
    monkeypatch.setenv("DBVISUAL_NO_BROWSER", "1")
    main.run(mode=mode)
    assert launched.call_args.kwargs["show"] is False
    monkeypatch.delenv("DBVISUAL_NO_BROWSER")
    main.run(mode=mode)
    assert launched.call_args.kwargs["show"] is True
