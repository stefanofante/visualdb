"""Exercise the installed DBVisual application on a clean Windows or macOS runner."""

import os
import socket
import sqlite3
import subprocess
import sys
import time
import tomllib
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from urllib.error import URLError
from urllib.request import urlopen

from browser_acceptance import check_workbook_tabs_and_hidden_dependencies
from browser_release import TARGET, check_discount_notebook, check_sales, open_page
from platformdirs import user_data_path


def check_demo(url: str, demo: Path, version: str) -> None:
    from playwright.sync_api import expect, sync_playwright

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from editions.acustica.smoke import verify_worksheets

    TARGET.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome")
        page = browser.new_page(locale="en-US", viewport={"width": 1440, "height": 900})
        open_page(page, url + "/about")
        expect(page.locator("body")).to_contain_text(version)
        print(f"Installed DBVisual reports {version}")
        open_page(page, url + "/connections")
        page.get_by_role("button", name="Open demo database", exact=True).click()
        chooser = page.get_by_role("dialog").filter(has_text="Sample database")
        for title in (
            "Measured T20",
            "Room treatment — SQLite formulas",
            "Optical filters and calibration",
            "Sales, costs and margins",
            "Purchases by supplier area",
            "Discount impact — Python notebook",
            "Tonal component detection",
        ):
            expect(chooser.get_by_text(title, exact=True)).to_be_visible(timeout=30000)
        with closing(sqlite3.connect(demo.as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert db.execute("SELECT COUNT(*) FROM sale").fetchone() == (10,)
            assert db.execute(
                "SELECT COUNT(*), COUNT(NULLIF(incident_mw, 0)) FROM op_spectrum"
            ).fetchone() == (94, 93)
        print("Seven examples, ten sales and 94 optical readings")
        app = SimpleNamespace(url=url)
        check_sales(app, page, expect, chooser=chooser)
        check_discount_notebook(app, page, expect)
        print("Sales analysis and discount notebook passed")
        check_workbook_tabs_and_hidden_dependencies(app, page, expect)
        print("Workbook import, hidden sheet formulas, navigation and application save passed")
        verify_worksheets(page, url, demo)
        browser.close()


def wait_windows_desktop(process):
    """Wait for this launch's native window and its embedded WebView2 process."""
    script = r"""
    $ErrorActionPreference = 'Stop'
    $root = [int]$env:DBVISUAL_LAUNCH_PID
    $until = (Get-Date).AddSeconds(75)
    do {
        $instances = @(Get-CimInstance Win32_Process -Filter "Name='DBVisual.exe' OR Name='msedgewebview2.exe'")
        $ids = @($root)
        do {
            $more = @($instances | Where-Object {
                $_.ParentProcessId -in $ids -and $_.ProcessId -notin $ids
            } | Select-Object -ExpandProperty ProcessId)
            $ids += $more
        } while ($more.Count)
        $owned = @($instances | Where-Object { $_.ProcessId -in $ids })
        $windows = @($owned | Where-Object { $_.Name -eq 'DBVisual.exe' } |
            ForEach-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue } |
            Where-Object { $_.MainWindowHandle -ne 0 })
        if ($windows.Count -and 'msedgewebview2.exe' -in $owned.Name) {
            Write-Output $windows[0].Id
            exit 0
        }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $until)
    throw 'DBVisual did not start its WebView2 window'
    """
    window = subprocess.check_output(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=dict(os.environ, DBVISUAL_LAUNCH_PID=str(process.pid)),
        text=True,
        timeout=90,
    )
    print("Verified native DBVisual window and WebView2")
    return int(window.strip())


def close_desktop(process, window):
    """Stop only this smoke test's tree, including the native host and kernel."""
    if process.poll() is not None:
        return
    if sys.platform == "win32":
        if window is not None:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "$p = Get-Process -Id ([int]$env:DBVISUAL_WINDOW_PID) -ErrorAction SilentlyContinue; "
                 "if ($p -and $p.Path -eq $env:DBVISUAL_TEST_BINARY) { $p.CloseMainWindow() }"],
                env=dict(os.environ, DBVISUAL_WINDOW_PID=str(window),
                         DBVISUAL_TEST_BINARY=process.args[0]),
                check=False,
            )
            try:
                process.wait(timeout=15)
                return
            except subprocess.TimeoutExpired:
                pass
        subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], check=False)
    else:
        process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(10)


def main(executable: Path) -> None:
    project = Path(__file__).resolve().parents[1] / "pyproject.toml"
    version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
    demo = user_data_path("dbvisual", appauthor=False) / "demo" / "DBVisual_Demo.sqlite"
    if demo.exists():
        raise SystemExit("Use a fresh profile for the installed demo test.")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with subprocess.Popen(
        [str(executable), "--mode", "desktop", "--port", str(port)],
        env=dict(os.environ, DBVISUAL_NO_BROWSER="1"),
    ) as process:
        window = None
        try:
            deadline = time.monotonic() + 90
            while process.poll() is None:
                try:
                    with urlopen(url + "/connections", timeout=5) as response:
                        assert b"nicegui" in response.read().lower()
                    break
                except URLError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.5)
            else:
                raise RuntimeError(f"Desktop startup failed ({process.returncode})")
            if sys.platform == "win32":
                window = wait_windows_desktop(process)
            check_demo(url, demo, version)
            assert process.poll() is None
        finally:
            close_desktop(process, window)


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
