"""Start the frozen app and request real UI routes before wrapping the installer."""

import argparse
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import urlopen

BINARIES = {
    "darwin": "DBVisual.app/Contents/MacOS/DBVisual",
    "win32": "DBVisual/DBVisual.exe",
    "linux": "DBVisual/DBVisual",
}


def check_layout(base_url: str, browser_name: str) -> None:
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as playwright:
        browser = getattr(playwright, browser_name).launch()
        page = browser.new_page()
        for width, height in [(360, 640), (785, 548), (1366, 768)]:
            page.set_viewport_size({"width": width, "height": height})
            page.goto(base_url + "/schema")
            expect(page.get_by_role("combobox", name="Open database", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

            page.goto(base_url + "/help")
            if width <= 840:
                page.locator("summary").filter(has_text="Guide topics").click()
            page.get_by_role("link", name="Local REST API", exact=True).click()
            expect(page.locator("#rest-api")).to_be_in_viewport()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.get_by_role("button", name="Back to app").click()
            expect(page).to_have_url(base_url + "/connections")
            menu = page.get_by_role("button", name="Menu", exact=True)
            navigation = page.get_by_role("navigation", name="Main navigation")
            if width <= 900:
                menu.click()
                expect(
                    navigation.get_by_role("button", name="Close menu")
                ).to_be_focused()
                page.keyboard.press("Escape")
                expect(menu).to_be_focused()
                expect(menu).to_have_attribute("aria-expanded", "false")
                menu.press("Enter")
            expect(
                navigation.get_by_role("link", name="Home", exact=True)
            ).to_have_attribute("aria-current", "page")
            navigation.get_by_role("link", name="Sheet", exact=True).click()
            sheet = page.locator('iframe.dbv-frame:visible[src*="/sheets"]')
            expect(sheet).to_be_visible()
            expect(
                sheet.content_frame.get_by_role("button", name="New sheet", exact=True)
            ).to_be_visible()
            page.goto(base_url + "/settings")
            identity = page.get_by_label("Current identity (email)", exact=True)
            identity.fill("draft@example.test")
            page.get_by_role("button", name="Help", exact=True).click()
            dialog = page.get_by_role("dialog")
            guide = dialog.frame_locator("iframe")
            heading = guide.get_by_role("heading", name="First steps", exact=True)
            expect(heading).to_have_css("font-size", "22px" if width <= 480 else "26px")
            if width <= 840:
                guide.locator("summary").filter(has_text="Guide topics").click()
            guide.get_by_role("link", name="Import a CSV file", exact=True).click()
            expect(guide.locator("#csv")).to_be_in_viewport()
            assert guide.locator(".hlp").evaluate(
                "e => [...e.querySelectorAll('a[href^=\"#\"]')].every("
                "a => document.getElementById(a.hash.slice(1)))"
            )
            guide.locator("#faq").scroll_into_view_if_needed()
            back = dialog.get_by_role("button", name="Back to app")
            expect(back).to_be_in_viewport()
            back.click()
            expect(identity).to_have_value("draft@example.test")
            page.goto(base_url + "/connections")
            page.get_by_role("button", name="New connection").click()
            editor = page.get_by_role("dialog").filter(
                has=page.get_by_label("Connection name")
            )
            expect(editor.get_by_label("Host", exact=True)).to_be_hidden()
            editor.get_by_role("button", name="Browse…").click()
            picker = page.get_by_role("dialog").filter(
                has=page.get_by_label("Folders and files")
            )
            expect(
                picker.get_by_role("button", name="Open", exact=True)
            ).to_be_in_viewport()
            picker.get_by_role("button", name="Cancel").click()
            expect(picker).to_have_count(0)
            expect(editor.get_by_label("Database file", exact=True)).to_have_value("")
            editor.get_by_role("button", name="Cancel").click()

        # Select the actual file through the loopback web picker, including a subfolder.
        with TemporaryDirectory() as test_folder:
            folder = Path(test_folder) / "Mario's data"
            folder.mkdir()
            path = folder / "Café customers.db"
            with sqlite3.connect(path) as connection:
                connection.execute("CREATE TABLE customer (id INTEGER PRIMARY KEY)")
            connection.close()
            page.get_by_role("button", name="New connection").click()
            editor = page.get_by_role("dialog").filter(
                has=page.get_by_label("Connection name")
            )
            editor.get_by_role("button", name="Browse…").click()
            picker = page.get_by_role("dialog").filter(
                has=page.get_by_label("Folders and files")
            )
            picker.get_by_label("Folder", exact=True).fill(test_folder)
            picker.get_by_role("button", name="Go", exact=True).click()
            for item in [folder.name + "/", path.name]:
                picker.get_by_role("combobox").click()
                page.get_by_role("option", name=item, exact=True).click()
                picker.get_by_role("button", name="Open", exact=True).click()
            expect(editor.get_by_label("Database file", exact=True)).to_have_value(
                str(path)
            )
            expect(editor.get_by_label("Connection name")).to_have_value(path.stem)
            editor.get_by_role("button", name="Test", exact=True).click()
            expect(editor.get_by_role("status")).to_have_text("Connection succeeded.")
            missing = folder / "missing.db"
            editor.get_by_label("Database file", exact=True).fill(str(missing))
            editor.get_by_role("button", name="Test", exact=True).click()
            expect(editor.get_by_role("status")).to_have_text(
                "Cannot open the file. Check the format, driver, lock and passphrase."
            )
            assert not missing.exists()
            editor.get_by_role("button", name="Cancel").click()
        browser.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", choices=["chromium", "webkit"])
    args = parser.parse_args()
    executable = Path(__file__).resolve().parents[1] / "dist" / BINARIES[sys.platform]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(os.environ, DBVISUAL_NO_BROWSER="1")
    with subprocess.Popen(
        [str(executable), "--mode", "web", "--port", str(port)], env=env
    ) as child:
        try:
            for route in ("/", "/connections", "/help"):
                deadline = time.monotonic() + 60
                while True:
                    if child.poll() is not None:
                        raise RuntimeError(
                            f"Frozen app exited with status {child.returncode}."
                        )
                    try:
                        with urlopen(
                            f"http://127.0.0.1:{port}{route}", timeout=5
                        ) as response:
                            if b"nicegui" not in response.read().lower():
                                raise RuntimeError(f"Unexpected response for {route}")
                        break
                    except URLError:
                        if time.monotonic() >= deadline:
                            raise
                        time.sleep(0.25)
            if args.browser:
                check_layout(f"http://127.0.0.1:{port}", args.browser)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()


if __name__ == "__main__":
    main()
