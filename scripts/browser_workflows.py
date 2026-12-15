"""Real-browser data workflow checks; evidence is written outside the checkout."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from browser_acceptance import App, open_page


def seed_formula(app):
    app.sql("update reading set level=4 where id=1")
    import sqlite3

    con = sqlite3.connect(next(app.data_dir.glob("*.db")))
    row = con.execute(
        "select queryspec_json from definitions where id=?", (app.ids["readings"],)
    ).fetchone()
    spec = json.loads(row[0])
    spec["analyses"] = [
        {
            "id": "an_workflow",
            "name": "Transmission",
            "refresh_seconds": 0,
            "formulas": [
                {
                    "id": "f_pct",
                    "name": "transmission",
                    "expression": "100 * level / 10",
                    "unit": "%",
                }
            ],
            "chart": {
                "type": "line",
                "x": {"ref": "id"},
                "series": [{"y": {"kind": "formula", "ref": "f_pct"}}],
            },
        }
    ]
    con.execute(
        "update definitions set queryspec_json=? where id=?",
        (json.dumps(spec), app.ids["readings"]),
    )
    con.commit()
    con.close()


def measure(page):
    # The socket can connect before the first page of rows arrives after restart.
    page.locator(".ag-root-wrapper").first.locator(
        ".ag-center-cols-container .ag-row .ag-cell"
    ).first.wait_for(state="visible")
    return page.evaluate("""() => {
      const grid=document.querySelector('.ag-root-wrapper');
      const cells=[...grid.querySelectorAll('.ag-center-cols-container .ag-row')];
      const viewport=grid.querySelector('.ag-body-viewport').getBoundingClientRect();
      const footer=document.querySelector('.q-footer')?.getBoundingClientRect();
      const bottom=Math.min(viewport.bottom,innerHeight,footer?.top??innerHeight);
      const cell=grid.querySelector('.ag-cell');
      return {font:getComputedStyle(cell).fontSize, rowHeight:cells[0]?.getBoundingClientRect().height,
        fullyVisible:cells.filter(e=>{const r=e.getBoundingClientRect(); return r.top>=viewport.top && r.bottom<=bottom}).length,
        zoom:devicePixelRatio, viewport:{width:innerWidth,height:innerHeight},
        overflow:document.documentElement.scrollWidth>innerWidth};
    }""")


def main():
    args = argparse.ArgumentParser()
    args.add_argument("--phase", choices=["before", "after"], default="after")
    args.add_argument(
        "--output", type=Path, default=Path(tempfile.gettempdir()) / "dbvisual-evidence"
    )
    opts = args.parse_args()
    target = opts.output.resolve()
    if target.is_relative_to(Path(__file__).resolve().parents[1]):
        raise SystemExit("Evidence must be outside the checkout")
    target.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    app = App()
    records = []
    try:
        seed_formula(app)
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page(
                viewport={"width": 1366, "height": 768}, device_scale_factor=1
            )
            for width, height in [(1366, 768), (800, 600), (360, 640)]:
                page.set_viewport_size({"width": width, "height": height})
                open_page(
                    page, f"{app.url}/sheets/{app.ids['readings']}?analysis=an_workflow"
                )
                page.wait_for_timeout(1500)
                page.screenshot(
                    path=str(target / f"{opts.phase}-{width}x{height}.png"),
                    full_page=True,
                )
                if page.locator(".ag-cell").first.is_visible():
                    records.append({"phase": opts.phase, **measure(page)})
            browser.close()
    finally:
        app.close()
    (target / f"{opts.phase}.json").write_text(
        json.dumps(records, indent=2), encoding="utf-8"
    )
    print(json.dumps({"evidence": str(target), "measurements": records}, indent=2))


if __name__ == "__main__":
    main()
