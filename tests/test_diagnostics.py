"""The diagnostics report names the installation without leaking secrets."""

from __future__ import annotations

import sys

import dbvisual
from dbvisual.app import cli, diagnostics


def test_report_covers_versions_drivers_and_folders(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "data_dir", lambda: tmp_path)
    facts = diagnostics.collect()
    assert facts["DBVisual"] == dbvisual.__version__
    assert facts["Build"] == "running from source"
    assert facts["User data folder"] == str(tmp_path)
    assert facts["Log file"].endswith("dbvisual.log")
    for label in (
        "Platform",
        "Python",
        "SQLite library",
        "nicegui (UI)",
        "SQLAlchemy (database layer)",
        "duckdb (DuckDB)",
        "pyodbc (SQL Server driver)",
        "ODBC drivers",
        "WebView2 runtime",
        "Keychain backend",
    ):
        assert facts[label], label
    # A driver that is absent is reported, never an exception.
    assert diagnostics._version("no-such-distribution") == "not installed"

    report = diagnostics.format_report(facts)
    assert report.count("\n") == len(facts) - 1
    assert diagnostics.write_report(tmp_path).read_text(encoding="utf-8") == (
        diagnostics.format_report() + "\n"
    )


def test_report_holds_no_secrets_or_environment(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(diagnostics, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("DBVISUAL_TEST_POSTGRES_URL", "postgresql://u:hunter2@h/db")
    assert "hunter2" not in diagnostics.format_report()


def test_cli_diagnostics_writes_the_file_and_does_not_start_the_app(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(diagnostics, "data_dir", lambda: tmp_path)
    monkeypatch.setattr(
        "dbvisual.app.main.run",
        lambda **_kw: (_ for _ in ()).throw(AssertionError("app started")),
    )
    monkeypatch.setattr(sys, "argv", ["dbvisual", "--diagnostics"])
    cli.main()
    printed = capsys.readouterr().out
    saved = (tmp_path / "diagnostics.txt").read_text(encoding="utf-8")
    assert "DBVisual" in printed and str(tmp_path) in printed
    assert saved.splitlines()[0].startswith("DBVisual")
