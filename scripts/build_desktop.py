"""Freeze DBVisual in the active Python environment on the target OS."""

import os
import platform
import subprocess
import sys
from pathlib import Path

import nicegui
from importlib.metadata import version

from desktop_metadata import finish_mac, project_version, windows_resource

ROOT = Path(__file__).resolve().parents[1]
DEMO_ASSETS = ROOT / "dbvisual" / "demo" / "assets"


def main(acustica=False) -> None:
    name = "DBVisual ACUSTICA" if acustica else "DBVisual"
    edition = ROOT / "editions" / "acustica"
    release = project_version()
    if version("dbvisual") != release:
        raise SystemExit("Install this checkout before freezing it.")
    (ROOT / "build").mkdir(exist_ok=True)
    args = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        name,
        "--onedir",
        "--windowed",
        "--specpath",
        str(ROOT / "build"),
        "--add-data",
        f"{Path(nicegui.__file__).parent}{os.pathsep}nicegui",
        # The sample database, at the path importlib.resources looks for it.
        "--add-data",
        f"{DEMO_ASSETS}{os.pathsep}{os.path.join('dbvisual', 'demo', 'assets')}",
        "--add-data",
        f"{ROOT / 'dbvisual' / 'locales'}{os.pathsep}{os.path.join('dbvisual', 'locales')}",
    ]
    acoustic_dir = os.path.join("editions", "acustica")
    for item in ("locales", "labels.json"):
        dest = os.path.join(acoustic_dir, item) if (edition / item).is_dir() else acoustic_dir
        args.extend(["--add-data", f"{edition / item}{os.pathsep}{dest}"])
    if acustica:
        args.extend(["--paths", str(ROOT), "--paths", str(edition)])
        for folder in ("seeds", "workbook-data"):
            args.extend(["--add-data", f"{edition / folder}{os.pathsep}{os.path.join(acoustic_dir, folder)}"])
        args.extend(["--add-data", f"{edition / 'prediction_r2.sql'}{os.pathsep}{acoustic_dir}"])
    for dist in ("dbvisual", "nicegui", "duckdb-engine", "keyring"):
        args.extend(["--copy-metadata", dist])
    for pkg in ("sqlglot.dialects", "duckdb_engine", "sqlalchemy.dialects"):
        args.extend(["--collect-submodules", pkg])
    for pkg in (
        "pymysql",
        "pyodbc",
        "psycopg",
        "psycopg_binary",
        "oracledb",
        "duckdb",
        "_duckdb",
    ):
        args.extend(["--hidden-import", pkg])
    if sys.platform in {"win32", "darwin"}:
        args.extend(["--hidden-import", "webview"])
    if sys.platform == "win32":
        resource = ROOT / "build" / "version.txt"
        resource.write_text(windows_resource(name, release), encoding="utf-8")
        args.extend(["--hidden-import", "keyring.backends.Windows", "--version-file", str(resource)])
    if sys.platform == "darwin":
        if platform.machine() != "arm64":
            raise SystemExit("Use an arm64 Python interpreter on Apple Silicon.")
        args.extend(
            [
                "--target-arch",
                "arm64",
                "--osx-bundle-identifier",
                "it.st-line.dbvisual.acustica" if acustica else "it.st-line.dbvisual",
                "--hidden-import",
                "keyring.backends.macOS",
            ]
        )
    if not (DEMO_ASSETS / "DBVisual_Demo.sqlite").is_file():
        raise SystemExit("Run `python -m dbvisual.demo.build` first.")
    try:
        revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        revision = ""
    if revision:
        revision_file = ROOT / "build" / "build-revision.txt"
        revision_file.write_text(revision, encoding="utf-8")
        args.extend(["--add-data", f"{revision_file}{os.pathsep}dbvisual"])
    subprocess.run([*args, str((edition if acustica else ROOT) / "main.py")], cwd=ROOT, check=True)
    if sys.platform == "darwin":
        finish_mac(ROOT / "dist" / f"{name}.app", release, name)


if __name__ == "__main__":
    main("--acustica" in sys.argv[1:])
