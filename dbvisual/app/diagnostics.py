"""What this installation is made of: versions, drivers, platform and folders.

A packaged build bundles its own Python, drivers and (on Windows) relies on the
system WebView2 runtime, so "which version of what is running here" differs per
platform and cannot be read from the source tree. The report collected here is
shown on the About page, printed by ``dbvisual --diagnostics`` and saved by the
desktop build workflow next to each installer.

Nothing secret is included: no connection details, no keychain contents, no
environment variables.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import platform
import sqlite3
import sys
from pathlib import Path

import dbvisual
from dbvisual.build_info import revision
from dbvisual.app.app_settings import data_dir, get_startup_mode

# Distribution name -> what it provides, in the order shown.
_PACKAGES = {
    "nicegui": "UI",
    "SQLAlchemy": "database layer",
    "pywebview": "desktop window",
    "duckdb": "DuckDB",
    "duckdb-engine": "DuckDB dialect",
    "psycopg": "PostgreSQL driver",
    "PyMySQL": "MySQL/MariaDB driver",
    "pyodbc": "SQL Server driver",
    "oracledb": "Oracle driver",
    "sqlglot": "SQL parser",
    "keyring": "system keychain",
    "cryptography": "encrypted vault",
    "openpyxl": "Excel snapshots",
}


def _version(distribution: str) -> str:
    try:
        return importlib.metadata.version(distribution)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


def _keyring_backend() -> str:
    try:
        import keyring

        backend = keyring.get_keyring()
        return f"{type(backend).__module__}.{type(backend).__name__}"
    except Exception as exc:  # a broken backend must not hide the rest
        return f"unavailable ({type(exc).__name__})"


def _odbc_drivers() -> str:
    """Installed ODBC drivers; SQL Server needs one that the OS provides."""
    try:
        import pyodbc

        return ", ".join(sorted(pyodbc.drivers())) or "none installed"
    except Exception as exc:
        return f"unavailable ({type(exc).__name__})"


def _webview2() -> str:
    """Version of the WebView2 runtime the Windows desktop window renders with."""
    if sys.platform != "win32":
        return "not applicable"
    import winreg

    client = (
        r"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    )
    for root, key in (
        (
            winreg.HKEY_LOCAL_MACHINE,
            client.replace("SOFTWARE", r"SOFTWARE\WOW6432Node"),
        ),
        (winreg.HKEY_LOCAL_MACHINE, client),
        (winreg.HKEY_CURRENT_USER, client),
    ):
        try:
            with winreg.OpenKey(root, key) as handle:
                version = winreg.QueryValueEx(handle, "pv")[0]
                if version and version != "0.0.0.0":
                    return str(version)
        except OSError:
            continue
    return "not found"


def collect() -> dict[str, str]:
    """Return the diagnostic facts as an ordered ``{label: value}`` mapping."""
    frozen = bool(getattr(sys, "frozen", False))
    folder = data_dir()
    facts = {
        "DBVisual": dbvisual.__version__,
        "Build": "packaged application" if frozen else "running from source",
        "Executable": sys.executable,
        "Platform": platform.platform(),
        "Machine": platform.machine(),
        "Python": f"{platform.python_version()} ({platform.python_implementation()})",
        "SQLite library": sqlite3.sqlite_version,
    }
    if revision():
        facts["Build revision"] = revision()
    for distribution, role in _PACKAGES.items():
        facts[f"{distribution} ({role})"] = _version(distribution)
    sqlcipher = importlib.util.find_spec("pysqlcipher3") or importlib.util.find_spec(
        "sqlcipher3"
    )
    facts["SQLCipher driver"] = "installed" if sqlcipher else "not installed"
    facts["ODBC drivers"] = _odbc_drivers()
    facts["WebView2 runtime"] = _webview2()
    facts["Keychain backend"] = _keyring_backend()
    facts["Startup mode"] = get_startup_mode()
    facts["User data folder"] = str(folder)
    facts["Log file"] = str(folder / "dbvisual.log")
    return facts


def format_report(facts: dict[str, str] | None = None) -> str:
    """Render the facts as aligned plain text, ready to paste into a report."""
    facts = facts or collect()
    width = max(len(label) for label in facts)
    return "\n".join(f"{label:<{width}}  {value}" for label, value in facts.items())


def write_report(folder: Path | None = None) -> Path:
    """Save the report as ``diagnostics.txt`` in ``folder`` (default: data folder)."""
    target = (folder or data_dir()) / "diagnostics.txt"
    target.write_text(format_report() + "\n", encoding="utf-8")
    return target
