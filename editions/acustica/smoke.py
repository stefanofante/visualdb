"""Start the installed edition and wait for its native window to render."""
from contextlib import ExitStack, closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import tomllib

from filelock import FileLock
from platformdirs import user_data_path

from playwright.sync_api import TimeoutError as PlaywrightTimeout, expect, sync_playwright


def verify_tonal_views(page):
    chart = "getElement(Number(document.querySelector('[_echarts_instance_]').id.slice(1))).chart.getOption()"
    ready = "document.querySelector('[_echarts_instance_]') && "
    for name, count in (("Grafico2 2003", 12), ("Grafico2", 14), ("Grafico1 2003", 11),
                        ("Grafico1", 13), ("Gr.Ton.", 3)):
        if name != "Grafico2 2003":
            page.locator(".ac-chart-choice").click()
            page.get_by_role("option", name=name, exact=True).click()
        page.wait_for_function(ready + f"{chart}.series.length === {count}")
    before = page.evaluate(chart + ".series[1].data[0]")
    cell = page.locator('.ac-editable-grid [row-index="1"] [col-id="livello_db"]')
    expect(page.get_by_role("listbox")).not_to_be_visible()
    editor = cell.locator('input')
    for attempt in range(3):
        try:
            cell.click()
            if not editor.is_visible():
                cell.press("F2")
            editor.fill("120", timeout=2500)
            editor.press("Enter", timeout=2500)
            break
        except PlaywrightTimeout:
            if attempt == 2:
                raise
    page.wait_for_function(ready + f"{chart}.series[0].data[1].value === 120 && "
                           + f"{chart}.series[1].data[0] !== {before}")


def verify_worksheets(port):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        window = browser.new_page(viewport={"width": 1680, "height": 1000})
        def active_page():
            frame = window.locator("iframe.dbv-frame:visible").first
            expect(frame).to_be_visible()
            return frame.element_handle().content_frame()
        base = f"http://127.0.0.1:{port}/acustica"
        for route in ("massa", "modi", "tonale", "parete-1", "p1", "facciata", "f", "solaio-3", "riverbero", "barriera"):
            window.goto(base)
            if route == "massa":
                project = Path(__file__).resolve().parents[2] / "pyproject.toml"
                version = tomllib.loads(project.read_text(encoding="utf-8"))["project"]["version"]
                expect(window.get_by_test_id("acustica-version")).to_have_text(f"DBVisual ACUSTICA {version}")
                print(f"Installed ACUSTICA reports {version}")
            window.locator(f'a[href="/acustica/{route}"]').click()
            page = active_page()
            expect(page.locator('.ag-center-cols-container .ag-cell').first).to_be_visible()
            expect(page.get_by_role('tab').nth(1)).to_be_visible()
            python_action = page.locator('[data-testid="workbook-python"]:visible')
            expect(python_action).to_be_visible()
            if route == "massa":
                page.get_by_role('tab').nth(1).click()
                expect(page.locator('.ac-source-cell')).to_contain_text('=C4*B4')
                expect(python_action).to_have_count(1)
                python_action.click()
                create = page.locator('[data-testid="workbook-new"]')
                expect(create).to_be_visible()
                window.keyboard.press('Escape')
                expect(create).to_be_hidden()
                page.locator('.ag-center-cols-container [col-id=D]:visible').filter(has_text='587.5').first.click()
                expect(page.locator('.ac-source-cell')).to_contain_text('=C5*B5')
                page.get_by_role('tab').first.click()
                page.locator('#edit-acoustic-formula').click()
                expect(page.locator('.cm-content')).to_contain_text('log10')
                window.keyboard.press('Escape')
            sheet_link = page.locator('a[href^="/sheets/"]')
            expect(sheet_link).to_be_visible()
            expect(page.locator('.ac-results').first).to_be_visible()
            # Enter a shipped form through its own ID, as from the Forms menu.
            record_link = page.locator('a[href^="/forms/"][href*="record=true"]')
            form_url = record_link.get_attribute('href').split('?')[0]
            window.goto(f"http://127.0.0.1:{port}{form_url}")
            page = window
            expect(page.locator('.ac-results').first).to_be_visible()
            window.locator('[data-testid=workspace-home]').click()
            home = active_page()
            home.locator(f'a[href="/acustica/{route}"]').click()
            window.locator('iframe.dbv-frame[src*="/acustica/"]:visible').first.wait_for()
            page = active_page()
            sheet_link = page.locator('a[href^="/sheets/"]')
            if route == "tonale":
                verify_tonal_views(page)
            if route not in ("riverbero", "barriera"):
                continue
            rt = route == "riverbero"
            column = "area_m2" if rt else "altezza_barriera_m"
            result = "t60_s" if rt else "attenuazione_db"
            cell = page.locator(f'.ac-editable-grid [row-index="0"] [col-id="{column}"]')
            output = page.locator(f'.ag-center-cols-container [col-id="{result}"]').first
            if not rt:
                cell = page.locator(f'.ac-input-{column} input')
            expect(output).not_to_have_text("")
            before = output.inner_text()
            float(before)
            new = str(float(cell.inner_text() if rt else cell.input_value()) + 0.5)
            table = "rt_surface" if rt else "geometria_barriera"
            path = user_data_path("DBVisual-ACUSTICA", appauthor=False) / (route + ".sqlite")
            query = f'SELECT count(*) FROM "{table}" WHERE "{column}" = ?'
            def saved_count():
                with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
                    return db.execute(query, (float(new),)).fetchone()[0]
            count = saved_count()
            if rt:
                cell.press("F2")
            editor = cell.locator('input') if rt else cell
            editor.fill(new)
            editor.press("Enter")
            deadline = time.monotonic() + 15
            while saved_count() == count and time.monotonic() < deadline:
                time.sleep(.1)
            assert saved_count() == count + 1, f"{table}.{column}: edit not committed"
            expect(output).not_to_have_text(before)
            expect(output).not_to_have_text("")
            float(output.inner_text())
            page.evaluate("location.reload()")
            if rt:
                expect(cell).to_have_text(new)
            else:
                expect(cell).to_have_value(new)
            sheet_link.click()
            window.locator('iframe.dbv-frame[src*="/sheets/"]:visible').first.wait_for()
            page = active_page()
            expect(page.locator('.ag-center-cols-container .ag-cell').first).to_be_visible()
            window.locator("[data-testid=workspace-home]").click()
            window.locator('iframe.dbv-frame[src*="/acustica?"]:visible').first.wait_for()
            expect(active_page().locator(f'a[href="/acustica/{route}"]')).to_be_visible()
            print(f"{route}: saved {column}={new}, recalculated {result}, opened Sheet")
        browser.close()


with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
    marker = Path(work) / "native"
    env = dict(os.environ, DBVISUAL_NATIVE_TEST=str(marker))
    if os.name == "nt":
        profile = user_data_path("DBVisual-ACUSTICA", appauthor=False, ensure_exists=True)
        # Reproduce an upgrade while the legacy browser edition still owns its lock.
        stack.enter_context(FileLock(str(profile / "running.lock")))
        startup = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Programs')"],
            text=True,
        ).strip()
        link = Path(startup) / "DBVisual ACUSTICA" / "DBVisual ACUSTICA.lnk"
        if not link.is_file():
            raise FileNotFoundError(link)
        env["DBVISUAL_TEST_SHORTCUT"] = str(link)
        pid = int(subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "(Start-Process -FilePath $env:DBVISUAL_TEST_SHORTCUT -PassThru).Id"],
            env=env, text=True,
        ))
        stack.callback(subprocess.run, ["taskkill", "/T", "/F", "/PID", str(pid)], check=False)
    else:
        child = subprocess.Popen([sys.argv[1]], env=env)
        stack.callback(child.terminate)
    for _ in range(120):
        ready = marker.read_text().split() if marker.exists() else []
        if len(ready) == 2 and ready[0] == "10":
            verify_worksheets(int(ready[1]))
            print("Embedded native window displayed ten workbooks")
            break
        time.sleep(1)
    else:
        if os.name == "nt" and (profile / "avvio.log").is_file():
            print((profile / "avvio.log").read_text(encoding="utf-8", errors="replace")[-5000:])
        raise TimeoutError("The installed native window did not display the acoustic catalogue")
