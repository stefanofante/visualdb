"""Exercise form design, source lineage, and live language changes in Chromium."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import browser_acceptance as acceptance
from playwright.sync_api import expect, sync_playwright

OUT = Path("verification-output/designer-localization")
OUT.mkdir(parents=True, exist_ok=True)


def metadata(app, name):
    with sqlite3.connect(next(app.data_dir.glob("*.db"))) as connection:
        return connection.execute(
            "SELECT id, queryspec_json FROM definitions WHERE name=?", (name,)
        ).fetchone()


def choose(page, label, value):
    page.get_by_label(label, exact=True).click()
    page.get_by_role("option", name=value, exact=True).click()


def design_record(app, context):
    page = context.new_page()
    acceptance.open_page(page, app.url + "/forms")
    page.get_by_role("button", name="New form", exact=True).click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Form name", exact=True).fill("Acceptance form")
    choose(page, "Connection", "shop")
    choose(page, "Main table", "employee")
    dialog.get_by_role("button", name="Save", exact=True).click()
    card = page.locator(".q-card").filter(
        has=page.get_by_text("Acceptance form", exact=True)
    )
    card.get_by_role("button", name="Open", exact=True).click()
    editor = acceptance.active_document(page, "/forms/")
    expect(editor.get_by_text("Record 1 of 6", exact=True)).to_be_visible()
    editor.get_by_role("button", name="Edit layout", exact=True).click()
    canvas = editor.locator("[data-testid=designer-canvas]")
    name = editor.locator('[data-designer-element="field:name"]')
    salary = editor.locator('[data-designer-element="field:salary"]')
    name.click()
    page.wait_for_timeout(200)
    for _ in range(6):
        name.press("Shift+ArrowLeft")
        page.wait_for_timeout(80)
    handle = salary.locator(".dbv-resize-handle").bounding_box()
    start = handle["x"] + handle["width"] / 2
    y = handle["y"] + handle["height"] / 2
    step = (canvas.bounding_box()["width"] - 24) / 12
    page.mouse.move(start, y)
    page.mouse.down()
    page.mouse.move(start - 6 * step, y, steps=12)
    page.mouse.up()
    page.wait_for_timeout(250)
    name.drag_to(canvas, target_position={"x": 40, "y": 40})
    page.wait_for_timeout(250)
    width = canvas.bounding_box()["width"]
    salary.drag_to(canvas, target_position={"x": int(width * 0.55), "y": 40})
    page.wait_for_timeout(300)
    name.click()
    page.wait_for_timeout(200)
    editor.get_by_label("Label", exact=True).fill("Employee name")
    editor.get_by_label("Label", exact=True).press("Tab")
    page.wait_for_timeout(300)
    editor.get_by_role("button", name="Preview", exact=True).click()
    preview = editor.get_by_role("dialog").last
    expect(preview.get_by_label("Employee name", exact=True)).to_have_attribute(
        "readonly", ""
    )
    assert preview.get_by_role("button", name="Save", exact=True).count() == 0
    preview.get_by_role("button", name="Close preview", exact=True).click()
    editor.get_by_role("button", name="Save layout", exact=True).click()
    expect(editor.get_by_label("Employee name", exact=True)).to_have_value("Ann")
    row = metadata(app, "Acceptance form")
    layout = json.loads(row[1])["layout"]
    a = next(e for e in layout if e["field"] == "name")
    b = next(e for e in layout if e["field"] == "salary")
    assert (
        a["row"] == b["row"] == 0 and a["width"] == b["width"] == 6 and b["column"] == 6
    ), (a, b)
    acceptance.open_page(page, f"{app.url}/forms/{row[0]}")
    expect(page.get_by_label("Employee name", exact=True)).to_have_value("Ann")
    page.get_by_label("Employee name", exact=True).fill("Designer edit")
    page.get_by_label("Employee name", exact=True).press("Tab")
    acceptance._save_form(page, expect)
    expect(page.get_by_text("Changes saved.", exact=True).last).to_be_visible()
    assert app.sql("SELECT name FROM employee WHERE id=1") == [("Designer edit",)]
    before = metadata(app, "Acceptance form")[1]
    page.get_by_role("button", name="Edit layout", exact=True).click()
    page.locator('[data-designer-element="field:name"]').click()
    page.get_by_label("Label", exact=True).fill("Cancelled label")
    page.get_by_role("button", name="Cancel", exact=True).click()
    assert metadata(app, "Acceptance form")[1] == before
    expect(page.get_by_label("Employee name", exact=True)).to_be_visible()
    page.get_by_role("button", name="Edit layout", exact=True).click()
    concurrent = json.loads(before)
    concurrent["source_limit"] = 49999
    concurrent = json.dumps(concurrent)
    with sqlite3.connect(next(app.data_dir.glob("*.db"))) as con:
        con.execute(
            "UPDATE definitions SET queryspec_json=? WHERE id=?", (concurrent, row[0])
        )
    page.get_by_role("button", name="Save layout", exact=True).click()
    expect(
        page.get_by_text("The definition changed. Reopen it before saving.", exact=True)
    ).to_be_visible()
    assert metadata(app, "Acceptance form")[1] == concurrent
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.set_viewport_size({"width": 460, "height": 900})
    page.screenshot(path=str(OUT / "record-narrow.png"), full_page=True)
    assert page.get_by_label("Employee name", exact=True).bounding_box()["width"] > 180
    print(
        "PASS create, drag, keyboard resize, preview, save, reopen, record edit, cancel, narrow layout",
        flush=True,
    )
    page.close()
    # A genuine pre-designer definition has none of the additive layout fields.
    old_id, old = metadata(app, "Staff form")
    legacy = json.loads(old)
    for key in ["layout", "layout_version", "mode", "source_limit"]:
        legacy.pop(key, None)
    for field in legacy["fields"]:
        field.pop("read_only", None)
    legacy = json.dumps(legacy)
    with sqlite3.connect(next(app.data_dir.glob("*.db"))) as con:
        con.execute(
            "UPDATE definitions SET queryspec_json=? WHERE id=?", (legacy, old_id)
        )
    old_page = context.new_page()
    acceptance.open_page(old_page, app.url + "/forms/" + str(old_id))
    expect(old_page.get_by_label("name", exact=True)).to_have_value("Designer edit")
    assert metadata(app, "Staff form")[1] == legacy
    old_page.close()
    print(
        "PASS stale designer refuses overwrite; genuine legacy definition opens without rewriting",
        flush=True,
    )


def sample_form(app, context):
    page = context.new_page()
    acceptance.open_page(page, app.url + "/connections")
    acceptance._sample_database(page)
    page.get_by_role("button", name="Open form: Sales and margins", exact=True).click()
    editor = acceptance.active_document(page, "/forms/")
    detail = editor.locator("[data-form-detail=sales_detail]")
    expect(detail).to_be_visible()
    editor.get_by_label("Period start", exact=True).fill("2026-01-01")
    editor.get_by_label("Period end", exact=True).fill("2026-02-28")
    editor.get_by_label("Period end", exact=True).press("Tab")
    choose(editor, "Sales area", "North")
    database = app.data_dir / "demo/DBVisual_Demo.sqlite"
    with sqlite3.connect(database) as con:
        expected = con.execute(
            "SELECT SUM(quantity*unit_price_eur),SUM(quantity*production_unit_cost_eur),SUM(quantity*(unit_price_eur-production_unit_cost_eur)),COUNT(*) FROM sale WHERE sale_date BETWEEN '2026-01-01' AND '2026-02-28' AND sales_area='North'"
        ).fetchone()
    # Only the gross margin is a KPI with its own unit and precision.
    expect(editor.locator("[data-form-summary=margin]")).to_have_text(
        f"{expected[2]:.2f} EUR"
    )
    for key, value in zip(("revenue", "cost"), expected[:2]):
        actual = editor.locator(f"[data-form-summary={key}]").inner_text()
        assert abs(float(actual) - value) < 1e-7, (key, actual, value)
    rows = detail.evaluate(
        "el=>{const a=getElement(Number(el.id.substring(1))).api,r=[];a.forEachNode(n=>r.push(n.data));return r}"
    )
    assert len(rows) == expected[3] and all(r["sales_area"] == "North" for r in rows)
    chart = editor.locator("[data-form-chart=margin_chart]")
    plotted = chart.evaluate(
        "el=>getElement(Number(el.id.substring(1))).chart.getOption().series.flatMap(s=>s.data).map(p=>Array.isArray(p.value)?p.value.at(-1):p.value)"
    )
    assert abs(sum(plotted) - expected[2]) < 1e-7
    page.screenshot(path=str(OUT / "sales-and-margins.png"), full_page=True)
    editor.get_by_role("button", name="Edit layout", exact=True).click()
    expect(editor.locator("[data-testid=form-designer]")).to_be_visible()
    editor.get_by_role("button", name="Cancel", exact=True).click()
    print(
        "PASS sample period + area, independent SQL totals, chart and detail, editable normal definition",
        flush=True,
    )
    page.close()


def languages(app, context):
    sheet = context.new_page()
    acceptance.open_page(sheet, app.url + "/sheets/" + app.ids["sheet"])
    sheet.get_by_role("button", name="Analyze", exact=True).click()
    panel = sheet.locator(".dbv-analysis")
    acceptance._prepare_panel(panel)
    # Isolate language changes from the independent periodic SQL refresh.
    interval = panel.get_by_label("Reread every (s)")
    interval.fill("0")
    interval.press("Tab")
    acceptance._choose(sheet, panel, "Value", "salary")
    with context.expect_page() as opened:
        panel.get_by_role("button", name="Open in another window", exact=True).click()
    other = opened.value
    other.wait_for_function("window.socket?.connected")
    cell = sheet.locator(
        '.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="salary"]'
    )
    cell.dblclick()
    sheet.keyboard.press("ControlOrMeta+A")
    sheet.keyboard.type("2000.5")
    sheet.keyboard.press("Enter")
    expect(cell).to_have_text("2000.5")
    expect(acceptance._status(other)).to_contain_text("Preview")
    # Persist a simple notebook with a visible execution count; opening it runs nothing.
    code = """import sys,platformdirs
platformdirs.user_data_dir=lambda *a,**k:sys.argv[1]
from dbvisual.app.notebook_store import save_notebook
from dbvisual.notebook.document import Notebook,Cell
save_notebook('Language acceptance',Notebook(cells=[Cell(source="execution=globals().get('execution',0)+1\\nprint('unchanged-result',execution)\\nprint(12.5, '2026-03-04')")]))
"""
    subprocess.run([sys.executable, "-c", code, str(app.data_dir)], check=True)
    notebook = context.new_page()
    acceptance.open_page(notebook, app.url + "/notebooks/Language%20acceptance")
    notebook.get_by_role("button", name="Run all", exact=True).click()
    output = notebook.get_by_text("unchanged-result 1", exact=False)
    expect(output).to_contain_text("12.5 2026-03-04", timeout=60000)
    initial_output = output.inner_text()
    chart_data = "el=>getElement(Number(el.id.substring(1))).chart.getOption().series.map(s=>({id:s.id,data:s.data}))"
    chart_before = other.locator(".nicegui-echart").first.evaluate(chart_data)
    assert any(point["value"][-1] == 2000.5 for point in chart_before[0]["data"])
    state_before = sheet.locator(".nicegui-aggrid").first.evaluate(
        "el=>{const api=getElement(Number(el.id.substring(1))).api;return {filter:api.getFilterModel(),sort:api.getColumnState(),selected:api.getSelectedRows(),page:api.paginationGetCurrentPage()}}"
    )
    settings = context.new_page()
    acceptance.open_page(settings, app.url + "/settings")
    queries_before = (app.data_dir / "queries.log").read_text(encoding="utf-8")
    for language, code in [("Italiano", "it"), ("Deutsch", "de"), ("English", "en")]:
        settings.locator("[data-testid=language-selector]").click()
        settings.get_by_role("option", name=language, exact=True).click()
        expect(sheet.locator("html")).to_have_attribute("lang", code)
        expect(other.locator("html")).to_have_attribute("lang", code)
        expect(notebook.locator("html")).to_have_attribute("lang", code)
        expect(cell).to_have_text("2000.5")
        expect(output).to_be_visible()
        expect(output).to_have_text(initial_output)
        assert (
            other.locator(".nicegui-echart").first.evaluate(chart_data) == chart_before
        )
        after = sheet.locator(".nicegui-aggrid").first.evaluate(
            "el=>{const api=getElement(Number(el.id.substring(1))).api;return {filter:api.getFilterModel(),sort:api.getColumnState(),selected:api.getSelectedRows(),page:api.paginationGetCurrentPage()}}"
        )
        assert after == state_before
        if code == "de":
            assert "Page totals" not in sheet.locator("body").inner_text()
            assert "Source =" not in sheet.locator(".dbv-analysis").inner_text()
            sheet.screenshot(path=str(OUT / "compact-german.png"), full_page=True)
            other.screenshot(path=str(OUT / "detached-german.png"), full_page=True)
    assert app.sql("SELECT salary FROM employee WHERE id=1") == [(1000.5,)]
    assert "unchanged-result 2" not in notebook.locator("body").inner_text()
    assert (app.data_dir / "queries.log").read_text(encoding="utf-8") == queries_before
    print(
        "PASS immediate languages across edited sheet, detached chart, executed notebook; numeric/date output and grid state retained",
        flush=True,
    )
    for page in [settings, notebook, other, sheet]:
        page.close()


def system_preferences(app, browser):
    context = browser.new_context(locale="ja-JP")
    context.add_init_script(
        "Object.defineProperty(navigator,'languages',{get:()=>['ja-JP','it-IT']})"
    )
    page = context.new_page()
    acceptance.open_page(page, app.url + "/settings")
    page.locator("[data-testid=language-selector]").click()
    page.get_by_role("option", name=re.compile(r"^System")).click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.locator("[data-testid=language-selector]").click()
    page.get_by_role("option", name="Italiano", exact=True).click()
    expect(page.locator("html")).to_have_attribute("lang", "it")
    page.close()
    app.restart()
    page = context.new_page()
    acceptance.open_page(page, app.url + "/settings")
    expect(page.locator("html")).to_have_attribute("lang", "it")
    page.locator("[data-testid=language-selector]").click()
    page.get_by_role("option", name=re.compile(r"^Sistema")).click()
    expect(page.locator("html")).to_have_attribute("lang", "en")
    page.close()
    app.restart()
    page = context.new_page()
    acceptance.open_page(page, app.url + "/settings")
    expect(page.locator("html")).to_have_attribute("lang", "en")
    assert (
        json.loads((app.data_dir / "settings.json").read_text(encoding="utf-8"))[
            "language"
        ]
        == "system"
    )
    context.close()
    for locale, expected in [("de-CH", "de"), ("pt-BR", "pt")]:
        region = browser.new_context(locale=locale)
        page = region.new_page()
        acceptance.open_page(page, app.url + "/help")
        expect(page.locator("html")).to_have_attribute("lang", expected)
        assert page.locator(".hlp-main").inner_text()
        page.screenshot(path=str(OUT / f"offline-help-{expected}.png"), full_page=True)
        region.close()
    print(
        "PASS Japanese primary + Italian secondary => English; explicit and System preferences survive restart; regional variants and offline Help",
        flush=True,
    )


def help_languages(app, browser):
    from dbvisual import i18n

    for language in i18n.LANGUAGES:
        messages = i18n.catalog(language)
        context = browser.new_context(locale=language)
        try:
            page = context.new_page()
            acceptance.open_page(page, app.url + "/settings")
            expect(page.locator("html")).to_have_attribute("lang", language)
            identity = page.get_by_label(
                messages["settings.current_identity_email_916d7f"], exact=True
            )
            identity.fill("draft@example.test")
            page.get_by_role(
                "button", name=messages["shell.help_c47ae1"], exact=True
            ).click()
            dialog = page.get_by_role("dialog")
            expect(dialog).to_have_accessible_name(
                messages["help.dbvisual_help_5a654b"]
            )
            expect(dialog.locator("iframe")).to_have_attribute(
                "title", messages["help.user_guide"]
            )
            guide = dialog.frame_locator("iframe")
            expect(guide.locator("html")).to_have_attribute("lang", language)
            expect(
                guide.get_by_role(
                    "heading", name=messages["help.99290d59716a"], exact=True
                )
            ).to_be_visible()
            guide.get_by_role(
                "link", name=messages["guide.outputs"], exact=True
            ).click()
            expect(guide.locator("#notebook-results")).to_be_in_viewport()
            page.set_viewport_size({"width": 320, "height": 720})
            toolbar = dialog.locator(".hlp-toolbar")
            assert toolbar.evaluate("""bar => {
                const bounds = bar.getBoundingClientRect();
                return [...bar.children].every(child => {
                    const rect = child.getBoundingClientRect();
                    return rect.top >= bounds.top && rect.bottom <= bounds.bottom &&
                        rect.left >= bounds.left && rect.right <= bounds.right;
                });
            }"""), language
            dialog.get_by_role(
                "button", name=messages["help.back_to_app_8a68b2"], exact=True
            ).click()
            expect(identity).to_have_value("draft@example.test")
        finally:
            context.close()
    print("PASS localized Help dialog, guide navigation and unsaved edits", flush=True)


def change_help_language(app, browser):
    from dbvisual import i18n
    from dbvisual.build_info import TITLE

    context = browser.new_context(
        locale="en-US", viewport={"width": 1320, "height": 840}
    )
    try:
        settings = context.new_page()
        guide = context.new_page()
        acceptance.open_page(settings, app.url + "/settings")
        acceptance.open_page(guide, app.url + "/help")
        expect(guide).to_have_title(TITLE)

        def choose_language(code):
            settings.locator("[data-testid=language-selector]").click()
            settings.get_by_role(
                "option", name=i18n.LANGUAGES[code], exact=True
            ).click()
            expect(guide.locator("html")).to_have_attribute("lang", code)
            expect(guide.locator("#notebook-results")).to_have_text(
                i18n.catalog(code)["guide.outputs"]
            )

        link = guide.locator('.hlp-sidebar a[href="#notebook-results"]')
        link.click()
        link.focus()
        heading = guide.locator("#notebook-results")
        expect(heading).to_be_in_viewport()
        top = heading.bounding_box()["y"]
        for code in ("de", "fr", "it", "pt", "es", "en"):
            choose_language(code)
            expect(heading).to_be_in_viewport()
            assert abs(heading.bounding_box()["y"] - top) < 5, code
            expect(link).to_be_focused()

        # A reader may have scrolled well beyond the last link they followed.
        section = guide.locator("#security")
        section.evaluate("el => el.scrollIntoView()")
        choose_language("fr")
        expect(section.locator("h2")).to_be_in_viewport()

        guide.set_viewport_size({"width": 320, "height": 720})
        guide.emulate_media(color_scheme="dark")
        expect(guide.locator("body")).to_have_class(re.compile(r"\bbody--dark\b"))
        index = guide.locator(".hlp-mobile-index")
        summary = index.locator("summary")
        summary.click()
        item = index.locator('a[href="#dashboard"]')
        expect(summary).to_have_css(
            "color", item.evaluate("el => getComputedStyle(el).color")
        )
        item.focus()
        choose_language("de")
        expect(item).to_be_visible()
        expect(item).to_be_focused()
        item.press("Enter")
        expect(guide.locator("#dashboard")).to_be_in_viewport()
        choose_language("it")
        expect(guide.locator("#dashboard")).to_be_in_viewport()
    finally:
        context.close()
    print(
        "PASS language changes preserve the reading position and index focus",
        flush=True,
    )


def main():
    acceptance._LAUNCHER = (
        """
from sqlalchemy import event,Engine
from pathlib import Path
import sys
def trace(connection,cursor,statement,parameters,context,executemany):
    with (Path(sys.argv[1])/'queries.log').open('a',encoding='utf-8') as stream:stream.write(statement+'\\n')
event.listen(Engine,'after_cursor_execute',trace)
"""
        + acceptance._LAUNCHER
    )
    app = acceptance.App()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(
                locale="en-US", viewport={"width": 1500, "height": 1000}
            )
            context.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(app.url)
                    else route.abort()
                ),
            )
            errors = []
            context.on(
                "page",
                lambda page: page.on(
                    "pageerror", lambda error: errors.append(str(error))
                ),
            )
            design_record(app, context)
            sample_form(app, context)
            languages(app, context)
            system_preferences(app, browser)
            help_languages(app, browser)
            change_help_language(app, browser)
            assert not errors, errors
            (OUT / "server.log").write_text(
                app._stderr.read_text(encoding="utf-8"), encoding="utf-8"
            )
            browser.close()
    except BaseException:
        (OUT / "server.log").write_text(
            app._stderr.read_text(encoding="utf-8"), encoding="utf-8"
        )
        raise
    finally:
        app.close()


if __name__ == "__main__":
    main()
