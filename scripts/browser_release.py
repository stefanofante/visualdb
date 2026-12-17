"""Release acceptance in Chromium; all evidence lives in a temporary directory."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from browser_acceptance import App, open_page, active_document
from browser_workflows import measure, seed_formula

TARGET = Path(tempfile.gettempdir()) / "dbvisual-evidence"
NATIVE = False


def seed(app):
    seed_formula(app)
    second = app.database.with_name("second.db")
    shutil.copyfile(app.database, second)
    with sqlite3.connect(second) as con:
        con.execute("update employee set name='Second database row' where id=1")
    app.sql(
        "create table observation(id integer primary key, department text, duration_min real, quantity integer, price real)"
    )
    for row in [
        (1, "Sales", 10, 4, 10),
        (2, "Sales", 20, 2, 15),
        (3, "Sales", None, 1, 20),
    ]:
        app.sql("insert into observation values(?,?,?,?,?)", *row)
    code = """import sys,platformdirs,json
platformdirs.user_data_dir=lambda *a,**k:sys.argv[1]
from dbvisual.app import state
from dbvisual.app.sheet_service import SheetSpec,resolve_saved_engine
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.analysis.model import AnalysisSpec,Chart,Series,FieldRef,FormulaField
s=state.init_state(use_keyring=False)
cid=s.store.create_connection("second","sqlite",database=sys.argv[2])
first=next(c for c in s.store.list_connections() if c["name"]=="shop")
_,md=resolve_saved_engine(first,s.secrets)
mean=AnalysisSpec(id="an_mean",name="Average",chart=Chart(type="column",x=FieldRef.source("department"),series=[Series(id="s_mean",name="Average time",y=FieldRef.source("duration_min"),aggregate="mean")]))
formula=FormulaField(id="f_calc",name="revenue",expression="quantity * price",unit="EUR")
calc=AnalysisSpec(id="an_calc",name="Revenue",formulas=[formula],chart=Chart(type="scatter",x=FieldRef.source("id"),series=[Series(id="s_calc",y=FieldRef.formula("f_calc"))]))
spec=SheetSpec(connection_id=first["id"],spec=build_queryspec(md,"observation",["department","duration_min","quantity","price"],[]),analyses=[mean,calc])
did=s.store.create_definition_in("Default","sheet","Observations",spec.to_json())
print(json.dumps({"first":first["id"],"second":cid,"observations":did}))
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(app.data_dir), str(second)],
        capture_output=True,
        text=True,
        check=True,
    )
    app.ids.update(json.loads(result.stdout))


def chart_option(page, index=-1):
    return (
        page.locator(".nicegui-echart")
        .nth(index)
        .evaluate("el=>getElement(Number(el.id.slice(1))).chart.getOption()")
    )


def click_point(page, index=0, chart_index=-1):
    chart = page.locator(".nicegui-echart").nth(chart_index)
    chart.scroll_into_view_if_needed()
    page.wait_for_timeout(1100)
    point = chart.evaluate(
        """(el,index)=>{
      const c=getElement(Number(el.id.slice(1))).chart,s=c.getModel().getSeriesByIndex(0);
      let xy;
      if(s.subType==='pie') {const l=s.getData().getItemLayout(index),a=(l.startAngle+l.endAngle)/2;xy=[l.cx+Math.cos(a)*l.r*.6,l.cy+Math.sin(a)*l.r*.6];}
      else {const v=s.getData().getRawDataItem(index);const data=v.value||v;xy=c.convertToPixel({seriesIndex:0},data);
        if(s.subType==='bar') {const horizontal=c.getOption().xAxis[0].type==='value';const base=c.convertToPixel({seriesIndex:0},horizontal?[0,data[1]]:[data[0],0]);xy=[(xy[0]+base[0])/2,(xy[1]+base[1])/2];}}
      return {x:xy[0],y:xy[1]};
    }""",
        index,
    )
    # The chart can be inside an editor tab. Target its own coordinates.
    chart.click(position=point)
    page.get_by_text("Chart value details", exact=True).wait_for()


def select(page, label, value, container=None):
    (container or page).get_by_label(label, exact=True).click()
    page.get_by_role("option", name=value, exact=True).click()
    page.keyboard.press("Tab")
    page.wait_for_timeout(350)


def check_menu(app, page, expect):
    open_page(page, app.url + "/connections")
    previous = page.locator("#dbv-menu-status").inner_text()
    before = page.locator(".dbv-page").bounding_box()
    entries = page.locator("[data-menu-help]")
    navigation = page.get_by_role("navigation", name="Main navigation")
    links = navigation.get_by_role("link")
    expect(navigation.get_by_text("Sample database", exact=True)).to_have_count(0)
    expect(links.first).to_be_visible()
    for link in links.all():
        assert link.get_attribute("data-menu-help")
    assert entries.count() == links.count()
    for item in entries.all():
        description = item.get_attribute("data-menu-help")
        assert description and description.endswith(".")
        item.hover()
        expect(page.locator("#dbv-menu-status")).to_have_text(description)
        item.focus()
        expect(page.locator("#dbv-menu-status")).to_have_text(description)
    page.locator(".dbv-page").hover()
    page.get_by_role("button", name="Help", exact=True).focus()
    expect(page.locator("#dbv-menu-status")).to_have_text(previous)
    assert page.locator(".dbv-page").bounding_box() == before
    page.get_by_role("link", name="Home", exact=True).hover()
    page.get_by_role("button", name="Close menu", exact=True).click()
    expect(page.locator("#dbv-menu-status")).to_have_text(previous)


def check_connections(app, page, expect):
    for name, connection_id, value in [
        ("second", app.ids["second"], "Second database row"),
        ("shop", app.ids["first"], "Ann"),
    ]:
        open_page(page, app.url + "/connections")
        assert page.get_by_text("PostgreSQL identity", exact=True).count() == 0
        home = page.locator(".dbv-home-row").filter(
            has=page.get_by_text(name, exact=True)
        )
        home.get_by_role("button", name="Open", exact=True).click()
        selector = page.locator(".dbv-selector")
        expect(selector).to_contain_text(name)
        data = active_document(page, "/schema")
        data.locator(".dbv-relation").filter(has_text="employee").get_by_role(
            "button", name="Open", exact=True
        ).click()
        sheet = active_document(page, "/sheets/0")
        assert (
            f"connection_id={connection_id}" in sheet.url
            and "table=employee" in sheet.url
        )
        expect(sheet.get_by_role("gridcell", name=value, exact=True)).to_be_visible()
        sheet.get_by_role("button", name="Back to Database", exact=True).click()
        active_document(page, "/schema")
        expect(selector).to_contain_text(name)


def check_lineage(app, page, expect):
    open_page(page, f"{app.url}/sheets/{app.ids['observations']}?analysis=an_mean")
    page.get_by_text("mean(duration_min)", exact=False).first.wait_for()
    option = chart_option(page)
    assert option["series"][0]["data"][0]["value"][1] == 15
    click_point(page)
    dialog = page.get_by_role("dialog").last
    expect(dialog).to_contain_text("2 valid contribution(s) of 3 rows")
    expect(dialog).to_contain_text("Excluded: NULL / missing value")
    for value in ["10.0", "20.0"]:
        expect(dialog).to_contain_text(value)
    dialog.screenshot(path=str(TARGET / "mean-contributors.png"))
    dialog.get_by_role("button", name="Close", exact=True).click()
    grid = page.locator(".nicegui-aggrid").first
    grid.evaluate(
        "el=>getElement(Number(el.id.slice(1))).api.applyColumnState({state:[{colId:'id',sort:'desc'}]})"
    )
    page.wait_for_timeout(500)
    click_point(page)
    expect(page.get_by_role("dialog").last).to_contain_text(
        "2 valid contribution(s) of 3 rows"
    )
    page.get_by_role("dialog").last.get_by_role(
        "button", name="Close", exact=True
    ).click()
    grid.evaluate(
        "el=>{const a=getElement(Number(el.id.slice(1))).api;a.setFilterModel({duration_min:{filterType:'number',type:'lessThan',filter:20}});a.onFilterChanged();}"
    )
    page.wait_for_timeout(700)
    page.wait_for_timeout(1200)
    actual = chart_option(page)["series"][0]["data"][0]["value"][1]
    assert actual == 10, (
        actual,
        grid.evaluate("el=>getElement(Number(el.id.slice(1))).api.getFilterModel()"),
    )
    click_point(page)
    expect(page.get_by_role("dialog").last).to_contain_text(
        "1 valid contribution(s) of 1 rows"
    )
    page.get_by_role("dialog").last.get_by_role(
        "button", name="Close", exact=True
    ).click()
    open_page(page, f"{app.url}/sheets/{app.ids['observations']}?analysis=an_calc")
    page.wait_for_timeout(500)
    click_point(page)
    detail = page.get_by_role("dialog").last
    for text in ["quantity * price", "quantity", "price", "40.0"]:
        expect(detail).to_contain_text(text)
    detail.screenshot(path=str(TARGET / "formula-operands.png"))


def check_appearance(app, page, expect, context):
    open_page(page, f"{app.url}/sheets/{app.ids['readings']}?analysis=an_workflow")
    settings = context.new_page()
    open_page(settings, app.url + "/settings")
    records = []
    for width, height in [(1366, 768), (800, 600)]:
        page.set_viewport_size({"width": width, "height": height})
        for density in ["Standard", "Compact"]:
            select(settings, "Display density", density)
            page.wait_for_timeout(500)
            measurements = measure(page)
            assert measurements["font"] == ("13px" if density == "Compact" else "14px")
            assert measurements["rowHeight"] == (28 if density == "Compact" else 42)
            records.append(dict(density=density, **measurements))
            page.screenshot(
                path=str(TARGET / f"{density.lower()}-{width}x{height}.png"),
                full_page=False,
            )
    select(settings, "Theme", "System")
    for scheme in ["dark", "light", "dark", "light"]:
        page.emulate_media(color_scheme=scheme)
        expect(page.locator("body")).to_have_class(
            __import__("re").compile(".*body--" + scheme + ".*")
        )
    grid = page.locator(".nicegui-aggrid").first
    grid.evaluate(
        "el=>{const a=getElement(Number(el.id.slice(1))).api;a.getDisplayedRowAtIndex(0).setSelected(true);a.getDisplayedRowAtIndex(0).setDataValue('level',5);}"
    )
    page.wait_for_function(
        """() => {const e=document.querySelector('.nicegui-echart'); const c=e&&getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value[1]===50;}"""
    )
    before = grid.evaluate(
        "el=>getElement(Number(el.id.slice(1))).api.getSelectedRows().map(r=>r.level)"
    )
    assert before == [5], ("selection after edit", before)
    select(settings, "Theme", "Dark")
    after_theme = grid.evaluate(
        "el=>getElement(Number(el.id.slice(1))).api.getSelectedRows().map(r=>r.level)"
    )
    assert after_theme == [5], ("selection after theme", after_theme)
    select(settings, "Display density", "Large")
    page.wait_for_timeout(600)
    assert (
        grid.evaluate(
            "el=>getElement(Number(el.id.slice(1))).api.getSelectedRows()[0].level"
        )
        == 5
    )
    assert measure(page)["rowHeight"] == 48
    assert (
        page.locator(".nicegui-echart").last.evaluate(
            "el=>getElement(Number(el.id.slice(1))).chart.getOption().textStyle.color"
        )
        == "#e5e7eb"
    )
    assert app.sql("select level from reading where id=1") == [(4,)]
    select(settings, "Display density", "Compact")
    page.reload()
    page.wait_for_timeout(1000)
    expect(page.locator("body")).to_have_class(
        __import__("re").compile(".*body--dark.*")
    )
    assert json.loads((app.data_dir / "settings.json").read_text())["theme"] == "dark"
    settings.close()
    # Disconnect the old client before the new server starts on the same port.
    # Otherwise its automatic reconnect can race the first navigation.
    page.goto("about:blank")
    app.restart()
    open_page(page, f"{app.url}/sheets/{app.ids['readings']}?analysis=an_workflow")
    assert measure(page)["rowHeight"] == 28
    expect(page.locator("body")).to_have_class(
        __import__("re").compile(".*body--dark.*")
    )
    records.append({"restart": "web", "theme": "dark", "density": "compact"})
    if NATIVE:
        page.goto("about:blank")
        app.restart(mode="desktop")
        open_page(page, f"{app.url}/sheets/{app.ids['readings']}?analysis=an_workflow")
        assert measure(page)["rowHeight"] == 28
        expect(page.locator("body")).to_have_class(
            __import__("re").compile(".*body--dark.*")
        )
        records.append({"restart": "desktop", "theme": "dark", "density": "compact"})
        print("NATIVE READY", flush=True)
        import time

        deadline = time.monotonic() + 45
        while (
            time.monotonic() < deadline
            and not (TARGET / "native-observed.txt").exists()
        ):
            time.sleep(0.5)
    (TARGET / "density.json").write_text(
        json.dumps(records, indent=2), encoding="utf-8"
    )
    return records


def check_csv(app, page, expect):
    open_page(page, f"{app.url}/schema?connection_id={app.ids['first']}")
    page.get_by_role("button", name="Import CSV", exact=True).click()
    dialog = page.get_by_role("dialog").last
    dialog.get_by_label("New table name", exact=True).fill("collision_import")
    dialog.locator("input[type=file]").set_input_files(
        {
            "name": "collision.csv",
            "mimeType": "text/csv",
            "buffer": b"id,name\n1,A\n 1,B\n",
        }
    )
    expect(dialog.get_by_role("button", name="Review DDL", exact=True)).to_be_enabled(
        timeout=10000
    )
    select(page, "Keep as text", "id", dialog)
    expect(dialog.get_by_role("button", name="Review DDL", exact=True)).to_be_disabled()
    dialog.get_by_label("New table name", exact=True).click()
    dialog.locator(".q-chip__icon--remove").first.click()
    expect(dialog.get_by_role("button", name="Review DDL", exact=True)).to_be_enabled(
        timeout=10000
    )
    page.wait_for_timeout(2000)
    id_row = dialog.locator("tbody tr").first
    expect(id_row).to_contain_text("Whole number")
    select(page, "Primary key", "No key (browse only)", dialog)
    dialog.get_by_role("button", name="Review DDL", exact=True).click()
    review = page.get_by_role("dialog").last
    expect(review).not_to_contain_text("PRIMARY KEY")
    review.get_by_role("button", name="Execute", exact=True).click()
    page.get_by_text(
        "Table collision_import created and loaded.", exact=True
    ).wait_for()
    assert app.sql("select id,name from collision_import order by name") == [
        (1, "A"),
        (1, "B"),
    ]
    records = [
        json.loads(line)
        for line in (app.data_dir.parent / "analysis-order.jsonl")
        .read_text()
        .splitlines()
    ]
    slow = [
        i for i, r in enumerate(records) if r["event"] == "end" and r["keep"] == ["id"]
    ]
    start = next(
        i
        for i, r in enumerate(records)
        if r["event"] == "begin" and r["keep"] == ["id"]
    )
    assert slow and any(
        r["event"] == "end" and r["keep"] == [] for r in records[start : slow[-1]]
    )
    (TARGET / "csv-analysis-order.json").write_text(json.dumps(records, indent=2))


def check_formula_workflow(app, page, expect):
    for width, height in [(1366, 768), (800, 600), (360, 640)]:
        page.set_viewport_size({"width": width, "height": height})
        open_page(page, f"{app.url}/sheets/{app.ids['readings']}?analysis=an_workflow")
        if width == 360:
            page.get_by_role("button", name="Data", exact=True).click()
        grid = page.locator(".nicegui-aggrid").first
        grid.evaluate(
            "el=>{const a=getElement(Number(el.id.slice(1))).api;a.ensureColumnVisible('level');a.getDisplayedRowAtIndex(0).setSelected(true);}"
        )
        cell = page.locator('.ag-center-cols-container [row-id="0"] [col-id="level"]')
        cell.dblclick()
        editor = page.locator(".ag-cell-inline-editing input")
        box = editor.bounding_box()
        row_box = cell.bounding_box()
        assert box["height"] <= row_box["height"] + 2
        editor.fill("5")
        page.keyboard.press("Enter")
        if width == 360:
            page.get_by_role("button", name="Analysis", exact=True).click()
        page.wait_for_function(
            """() => {const e=document.querySelector('.nicegui-echart');const c=e&&getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value[1]===50;}"""
        )
        page.get_by_role("tab", name="Formulas", exact=True).click()
        page.get_by_role("button", name="Edit transmission", exact=True).click()
        dialog = page.get_by_role("dialog").last
        expect(dialog.get_by_role("cell", name="50%", exact=True)).to_be_visible()
        dialog.screenshot(path=str(TARGET / f"formula-draft-{width}.png"))
        dialog.get_by_role("button", name="Cancel", exact=True).click()
        page.get_by_role("tab", name="Charts", exact=True).click()
        page.get_by_role("button", name="Discard edits", exact=True).click()
        page.get_by_role("dialog").last.get_by_role(
            "button", name="Discard changes", exact=True
        ).click()
        page.wait_for_function(
            """() => {const e=document.querySelector('.nicegui-echart');const c=e&&getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value[1]===40;}"""
        )
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.screenshot(path=str(TARGET / f"after-{width}x{height}.png"))
    page.set_viewport_size({"width": 1366, "height": 768})


def open_example(app, page, label, *, chooser=None):
    if chooser is None:
        open_page(page, app.url + "/connections")
        page.get_by_role("button", name="Open demo database", exact=True).click()
        chooser = page.get_by_role("dialog").filter(has_text="Sample database")
    chooser.get_by_role("button", name=label, exact=True).click()
    return active_document(
        page, "/notebooks/" if label.startswith("Open notebook") else "/sheets/"
    )


def set_period(page, start, end):
    page.get_by_label("Period start", exact=True).click()
    page.page.keyboard.press("ControlOrMeta+A")
    page.page.keyboard.type(start, delay=30)
    page.get_by_label("Period start", exact=True).press("Tab")
    page.wait_for_timeout(350)
    actual_start = page.get_by_label("Period start", exact=True).input_value()
    assert actual_start == start, ("start before end", start, actual_start)
    page.get_by_label("Period end", exact=True).click()
    page.page.keyboard.press("ControlOrMeta+A")
    page.page.keyboard.type(end, delay=30)
    page.get_by_label("Period end", exact=True).press("Tab")
    page.wait_for_timeout(350)
    actual_start = page.get_by_label("Period start", exact=True).input_value()
    actual_end = page.get_by_label("Period end", exact=True).input_value()
    assert (actual_start, actual_end) == (start, end), (
        "period before apply",
        start,
        end,
        actual_start,
        actual_end,
    )
    page.get_by_role("button", name="Apply filters", exact=True).click()


def check_sales(app, page, expect, *, chooser=None):
    page = open_example(app, page, "Open analysis: Sales, costs and margins", chooser=chooser)
    page.get_by_role("button", name="Show chart data", exact=True).wait_for()
    page.wait_for_function(
        """() => {
            const e = [...document.querySelectorAll('.nicegui-echart')].at(-1);
            const c = e && getElement(Number(e.id.slice(1)))?.chart;
            return Boolean(c?.getOption()?.series?.[0]?.data?.length);
        }"""
    )
    data = chart_option(page)["series"][0]["data"]
    assert [(p["name"], p["value"]) for p in data] == [("North", 300), ("South", 200)]
    expect(page.locator(".dbv-analysis")).to_contain_text("100% = 500 EUR")
    click_point(page, 0)
    detail = page.get_by_role("dialog").last
    for text in [
        "sale_id",
        "product",
        "quantity",
        "unit_price_eur",
        "revenue_eur",
        "300.0",
    ]:
        expect(detail).to_contain_text(text)
    detail.get_by_role("button", name="Close", exact=True).click()
    page.locator(".nicegui-aggrid").first.evaluate(
        "el=>getElement(Number(el.id.slice(1))).api.ensureColumnVisible('quantity')"
    )
    cell = page.locator('.ag-center-cols-container [row-id="0"] [col-id="quantity"]')
    cell.dblclick()
    page.locator(".ag-cell-inline-editing input").fill("8")
    page.page.keyboard.press("Enter")
    page.wait_for_function(
        """() => {const e=document.querySelector('.nicegui-echart');if(!e)return false;const c=getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value===400;}"""
    )
    data = chart_option(page)["series"][0]["data"]
    assert sum(p["value"] for p in data) == 600
    expect(page.locator(".dbv-analysis")).to_contain_text("100% = 600 EUR")
    expect(page.locator(".dbv-analysis")).to_contain_text("Preview")
    click_point(page, 0)
    detail = page.get_by_role("dialog").last
    for text in ["400.0", "240.0", "160.0", "production_unit_cost_eur"]:
        expect(detail).to_contain_text(text)
    detail.screenshot(path=str(TARGET / "sales-north-draft-400.png"))
    detail.get_by_role("button", name="Close", exact=True).click()
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("dialog").last.get_by_role(
        "button", name="Save changes", exact=True
    ).click()
    page.get_by_text("Changes saved.", exact=True).wait_for()
    set_period(page, "2026-02-01", "2026-02-28")
    page.wait_for_timeout(900)
    data = chart_option(page)["series"][0]["data"]
    assert sum(p["value"] for p in data) == 920
    click_point(page, 0)
    detail = page.get_by_role("dialog").last
    expect(detail).to_contain_text("2026-02")
    expect(detail).not_to_contain_text("2026-01-10")
    detail.get_by_role("button", name="Close", exact=True).click()
    # Restore the known notebook acceptance dataset through the same editor.
    set_period(page, "2026-01-01", "2026-01-31")
    page.wait_for_function(
        """() => {const e=document.querySelector('.nicegui-echart'); const c=e&&getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value===400;}"""
    )
    page.wait_for_timeout(1000)
    page.locator(".nicegui-aggrid").first.evaluate(
        "el=>getElement(Number(el.id.slice(1))).api.ensureColumnVisible('quantity')"
    )
    cell = page.locator('.ag-center-cols-container [row-id="0"] [col-id="quantity"]')
    cell.dblclick()
    page.locator(".ag-cell-inline-editing input").fill("6")
    page.page.keyboard.press("Enter")
    page.get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("dialog").last.get_by_role(
        "button", name="Save changes", exact=True
    ).click()
    page.get_by_text("Changes saved.", exact=True).wait_for()


def check_discount_notebook(app, page, expect):
    page = open_example(app, page, "Open notebook: Discount impact — Python notebook")
    page.get_by_text("Kernel: not started", exact=True).wait_for()
    editors = page.get_by_label("Python cell", exact=True)
    for rate, extra in [("0.10", "4"), ("0.20", "10"), ("0.40", None)]:
        if rate != "0.10":
            config = editors.nth(0).locator(".cm-content")
            text = "\n".join(config.locator(".cm-line").all_inner_texts())
            import re

            config.click()
            page.page.keyboard.press("ControlOrMeta+A")
            page.page.keyboard.insert_text(
                re.sub(r"discount = [0-9.]+", "discount = " + rate, text)
            )
        page.get_by_role("button", name="Restart kernel", exact=True).click()
        confirm = page.get_by_role("dialog").get_by_role(
            "button", name="Restart kernel", exact=True
        )
        if rate != "0.10":
            confirm.wait_for()
            confirm.click()
        page.get_by_text("Kernel: idle", exact=True).wait_for(timeout=30000)
        page.get_by_role("button", name="Run all", exact=True).click()
        page.get_by_text("Published: Discount impact by product", exact=True).wait_for(
            timeout=30000
        )
        page.get_by_text("Kernel: idle", exact=True).wait_for(timeout=30000)
        page.wait_for_timeout(700)
        if extra is None:
            page.get_by_role(
                "cell",
                name="Margin cannot be recovered by increasing volume",
                exact=True,
            ).first.wait_for(timeout=30000)
            expect(
                page.get_by_text(
                    "Margin cannot be recovered by increasing volume", exact=False
                ).first
            ).to_be_visible()
            # Revenue still has a series even when margin cannot be recovered.
            expect(page.locator(".nicegui-echart")).to_have_count(1)
        else:
            page.wait_for_function(
                """wanted => {const e=document.querySelector('.nicegui-echart');const c=e&&getElement(Number(e.id.slice(1))).chart;return c?.getOption().series[0].data[0].value[0]===wanted;}""",
                arg=int(extra),
                timeout=30000,
            )
            option = chart_option(page, 0)
            value = option["series"][0]["data"][0]["value"][0]
            assert value == int(extra), (rate, value)
            click_point(page, chart_index=0)
            detail = page.get_by_role("dialog").last
            for text in [
                "sale_id",
                "unit_price_eur",
                "production_unit_cost_eur",
                "Desk lamp",
            ]:
                expect(detail).to_contain_text(text)
            detail.screenshot(path=str(TARGET / f"discount-{rate}.png"))
            detail.get_by_role("button", name="Close", exact=True).click()
        page.page.screenshot(path=str(TARGET / f"notebook-{rate}.png"), full_page=True)


def main():
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    global NATIVE
    NATIVE = args.native
    only = set(filter(None, args.only.split(",")))
    TARGET.mkdir(exist_ok=True)
    import browser_acceptance as acceptance
    from playwright.sync_api import expect, sync_playwright

    instrumentation = """from dbvisual.app.pages import schema as csv_page
from pathlib import Path
import json,time
original_analyze=csv_page.analyze_csv
def delayed_analyze(*args,**kwargs):
    keep=sorted(args[3] if len(args)>3 else kwargs.get("keep_text",[]))
    log=Path(sys.argv[1]).parent / "analysis-order.jsonl"
    with log.open("a") as out:out.write(json.dumps(dict(event="begin",keep=keep))+"\\n")
    time.sleep(1.7 if "id" in keep else .05)
    result=original_analyze(*args,**kwargs)
    with log.open("a") as out:out.write(json.dumps(dict(event="end",keep=keep))+"\\n")
    return result
csv_page.analyze_csv=delayed_analyze
"""
    acceptance._LAUNCHER = acceptance._LAUNCHER.replace(
        'run(mode="web", port=int(sys.argv[2]))',
        instrumentation + '\nrun(mode="web", port=int(sys.argv[2]))',
    )
    app = App()
    outcomes = {}
    try:
        seed(app)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            context = browser.new_context(
                viewport={"width": 1366, "height": 768}, device_scale_factor=1
            )
            page = context.new_page()
            page.on("pageerror", lambda error: print("BROWSER ERROR", error))
            for name, check in [
                ("menu", check_menu),
                ("connections", check_connections),
                ("lineage", check_lineage),
                ("formula_workflow", check_formula_workflow),
                ("csv", check_csv),
                ("sales", check_sales),
                ("discount_notebook", check_discount_notebook),
            ]:
                if only and name not in only:
                    continue
                try:
                    check(app, page, expect)
                except Exception:
                    page.screenshot(
                        path=str(TARGET / f"failed-{name}.png"), full_page=True
                    )
                    raise
                outcomes[name] = "PASS"
                print("PASS", name, flush=True)
            if not only or "density" in only:
                outcomes["density"] = check_appearance(app, page, expect, context)
            browser.close()
    finally:
        if hasattr(app, "_stderr"):
            log = app._stderr.read_text(encoding="utf-8")
            (TARGET / "browser-server.log").write_text(log, encoding="utf-8")
            if "Traceback" in log:
                print(log[-7000:])
        order = app.data_dir.parent / "analysis-order.jsonl"
        if order.exists():
            shutil.copyfile(order, TARGET / "last-csv-analysis-order.jsonl")
        app.close()
        (TARGET / "browser-release.json").write_text(
            json.dumps(outcomes, indent=2), encoding="utf-8"
        )
    print(json.dumps(outcomes, indent=2))


if __name__ == "__main__":
    main()
