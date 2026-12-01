"""Record what a desktop build was made of, next to the installer it produced.

Writes two files into ``dist/environment/``:

* ``requirements-<platform>-<machine>.txt`` - every Python distribution resolved
  in the build environment, with its exact version (``pip freeze``). The version
  ranges in ``pyproject.toml`` resolve differently over time and per platform;
  this is the list a given installer actually contains.
* ``diagnostics-<platform>-<machine>.txt`` - the report the frozen application
  gives about itself (``DBVisual --diagnostics``): bundled Python, drivers that
  import, ODBC drivers, WebView2 runtime, keychain backend.

Run after ``scripts/build_desktop.py``. The desktop workflow uploads the folder
as a build artifact.
"""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from pathlib import Path

from platformdirs import user_data_dir

REPO = Path(__file__).resolve().parents[1]
BINARIES = {
    "darwin": "DBVisual.app/Contents/MacOS/DBVisual",
    "win32": "DBVisual/DBVisual.exe",
    "linux": "DBVisual/DBVisual",
}


def main() -> None:
    target = REPO / "dist" / "environment"
    target.mkdir(parents=True, exist_ok=True)
    tag = f"{sys.platform}-{platform.machine().lower()}"

    frozen = subprocess.run(
        [sys.executable, "-m", "pip", "freeze", "--exclude-editable"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (target / f"requirements-{tag}.txt").write_text(frozen, encoding="utf-8")

    executable = REPO / "dist" / BINARIES[sys.platform]
    # The windowed Windows build has no console, so the application writes the
    # report to its user data folder; copy it from there.
    subprocess.run([str(executable), "--diagnostics"], check=True, timeout=180)
    report = Path(user_data_dir("dbvisual", appauthor=False)) / "diagnostics.txt"
    shutil.copyfile(report, target / f"diagnostics-{tag}.txt")
    print((target / f"diagnostics-{tag}.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
