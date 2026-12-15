from dbvisual.app.analysis.charts import build_plot
from dbvisual.app.analysis.dataset import build_revision
from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef, Series
from dbvisual.app.components.grid import SheetGrid
from dbvisual.app.grouping import Level, outline
from dbvisual.app.report_service import group_with_subtotals
from dbvisual.app.sheet_service import SheetView, SheetColumn
from dbvisual.app.validation import SubmitRule


def test_typed_groups_composite_captions_and_collapse():
    rows = [
        dict(region="A", code=c, label="Sample", n=i)
        for i, c in enumerate([1, True, "1", None, 2, 2])
    ]
    level = Level(("region", "code"), "label")
    groups = group_with_subtotals(rows, [level], {"n": "avg"})
    assert len({g.caption for g in groups}) == len(groups) == 5
    duplicate = next(g for g in groups if g.count == 2)
    assert duplicate.subtotals["n"] == 4.5
    nodes = list(outline(groups, set()))
    cut = list(outline(groups, {nodes[0].path}))
    assert cut[0].closed and not cut[0].rows
    assert cut[0].count == nodes[0].count
    rows[-1]["label"] = "Other"
    assert any("⚠" in g.caption for g in group_with_subtotals(rows, [level], {}))


def test_nested_captions_and_keys_survive_json_and_legacy_views():
    import json
    from dbvisual.app.grouping import nested_levels
    from dbvisual.app.report_service import flatten_group_rows

    rows = [dict(area=1, region="North", product=2, variant=v,
                 label="Panel", batch=k, lot=f"Unit {k}", qty=1)
            for v, k in [("A", 1), ("B", 2), ("A", 3)]]
    saved = {"product": {"caption": "label", "extra": ["variant"]},
             "batch": {"caption": "lot"}}
    fields = ["area", "product", "batch"]
    levels = nested_levels(fields, [], "region", json.loads(json.dumps(saved)))
    roots = group_with_subtotals(rows, levels, {"qty": "sum"})
    assert roots[0].caption == "North"
    products = roots[0].groups
    assert len({p.caption for p in products}) == 2
    assert sorted(p.subtotals["qty"] for p in products) == [1, 2]
    assert {g.caption for p in products for g in p.groups} == {"Unit 1", "Unit 2", "Unit 3"}
    assert "Unit 3" in str(flatten_group_rows(roots, list(rows[0])))
    assert nested_levels(fields, [], "region", {})[1:] == [Level(("product",)), Level(("batch",))]


def test_chart_preserves_groups_and_contributors():
    rows = [
        dict(site=site, code=1, caption="Same", value=i)
        for i, site in enumerate(["A", "A", "B", "B"], 1)
    ]
    revision = build_revision(rows, list(rows[0]), key_fields=[])
    src = FieldRef.source
    model = AnalysisSpec(
        chart=Chart(
            type="column",
            x=src("code"),
            x_keys=[src("site")],
            x_label=src("caption"),
            series=[Series(y=src("value"), aggregate="sum")],
        )
    )
    plot = build_plot(revision, model)
    assert sorted(p["y"] for p in plot.table) == [3, 7]
    assert len({p["x"] for p in plot.table}) == 2
    assert len(plot.lineage) == 2


def test_cross_field_messages_follow_row_id(monkeypatch):
    view = SheetView(
        "records", [SheetColumn(k, k, "records", k, True) for k in ("lower", "upper")]
    )
    monkeypatch.setattr(SheetGrid, "_build", lambda _: None)
    monkeypatch.setattr(SheetGrid, "_refresh", lambda _: None)
    grid = SheetGrid(
        view,
        [{"lower": 10, "upper": 9}, {"lower": 2, "upper": 4}],
        submit_rules=[
            SubmitRule(
                kind="expression",
                expression="lower <= upper",
                fields=["lower", "upper"],
                message="Interval",
            )
        ],
    )
    rid = grid.rows[0][grid._ID]
    grid.rows.reverse()
    assert set(grid.validate_all()[rid]) == {"lower", "upper"}
    grid.rows[-1]["upper"] = 30
    assert not grid.validate_all()
    grid._dirty_ids.add(rid)
    grid.server_error(ValueError("UNIQUE constraint failed: records.upper"))
    assert grid._errors()[0][:2] == (rid, "upper")


def test_grid_json_does_not_round_keys_or_high_precision_fractions():
    import json
    from datetime import time
    from decimal import Decimal
    from dbvisual.app.numeric import browser_row
    source = dict(key=2**53 + 1, instant=time(9, 3, 10), number=Decimal("3.50"),
                  tiny=Decimal("1e-400"), precise=Decimal("0.100000000000000000000000000000001"))
    from nicegui.json import dumps
    sent = json.loads(dumps(browser_row(source)))
    assert sent["key"] == str(source["key"])
    assert sent["instant"] == "09:03:10" and source["instant"] == time(9, 3, 10)
    assert sent["number"] == 3.5
    assert Decimal(sent["tiny"]) == source["tiny"]
    assert sent["precise"] == str(source["precise"])


def test_expansion_paths_preserve_large_decimal_keys():
    from decimal import Decimal
    from dbvisual.app.grouping import token

    a = Decimal("123456789012345678901234567890.01")
    b = Decimal("123456789012345678901234567890.02")
    assert token(a) != token(b)
    assert token((a, "left")) != token((b, "left"))
    assert token(Decimal("1.0")) == token(Decimal("1.00"))
    assert token(Decimal("-0.00")) == token(Decimal(0))
