import sqlite3
from decimal import Decimal

import pytest

from dbvisual.app.measures import Measure, all_measures, bind, evaluate, save, validate
from dbvisual.meta.store import MetadataStore


def sales():
    from pathlib import Path

    with sqlite3.connect(
        Path("dbvisual/demo/assets/DBVisual_Demo.sqlite").resolve().as_uri()
        + "?mode=ro",
        uri=True,
    ) as db:
        db.row_factory = sqlite3.Row
        return [
            dict(r)
            for r in db.execute("select * from sale where sale_date like '2026-04%'")
        ]


def book(rows, discount=0):
    measures = {}
    for name, expr in [
        ("revenue", f"quantity * unit_price_eur * (1 - {discount})"),
        ("cost", "quantity * production_unit_cost_eur"),
        ("margin", "revenue - cost"),
        ("rate", "100 * sum(margin) / sum(revenue)"),
    ]:
        item = Measure(
            name=name,
            source="sales",
            expression=expr,
            operands=bind(expr, rows[0], measures),
            level="group" if name == "rate" else "row",
        )
        measures[item.id] = item
    return measures


@pytest.mark.parametrize(
    "area,discount,expected",
    [
        ("North", 0, (1000, 600, 400, 40)),
        ("South", 0, (0, 30, -30, None)),
        ("", 0, (1000, 630, 370, 37)),
        ("", 0.1, (900, 630, 270, 30)),
    ],
)
def test_april_sale(area, discount, expected):
    rows = [r for r in sales() if not area or r["sales_area"] == area]
    catalog = book(rows, discount)
    results = [evaluate(catalog, k, rows, keys=["sale_id"]) for k in catalog]
    assert tuple(r.value for r in results) == expected
    assert all(r.included == tuple((row["sale_id"],) for row in rows) for r in results)
    assert bool(results[-1].reason) == (expected[-1] is None)
    if not area:
        assert len({r["product_id"] for r in rows}) == 2
    assert all(r.source_revision == results[0].source_revision for r in results)


def test_precision_states_and_guard():
    rows = [
        {"x": Decimal("137893992676389821236598178.00230456")},
        {"x": None},
        {"x": 0},
        {"x": "bad"},
        {"x": ""},
    ]
    m = Measure(
        name="cost",
        source="x",
        expression="x + 0.00000001",
        operands=bind("x", ["x"], {}),
    )
    result = evaluate({m.id: m}, m.id, rows, preview=True)
    assert result.value == Decimal("137893992676389821236598178.00230458")
    assert [s for _, _, s in result.details] == ["", "null", "", "invalid", "empty"]
    assert evaluate({m.id: m}, m.id, []).reason == "empty"
    with pytest.raises(ValueError, match="grain"):
        evaluate({m.id: m}, m.id, rows * 2, keys=["x"])
    m.operands["x"].revision = "r1"
    with pytest.raises(ValueError, match="stale"):
        evaluate({m.id: m}, m.id, rows)
    m.operands["x"].kind = "measure"
    m.operands["x"].target = m.id
    with pytest.raises(ValueError, match="cost"):
        validate({m.id: m})


@pytest.mark.parametrize(
    "bad", ["sum(sum(x))", "x.__class__", "open(x)", "x**100", "[1][0]"]
)
def test_restricted(bad):
    with pytest.raises(ValueError):
        bind(bad, ["x"], {})


def test_task_uses_measure(tmp_path):
    from dbvisual.meta import objects

    store = MetadataStore(tmp_path / "task.db")
    app = store.create_application("Rates")
    rows = sales()
    m = save(store, app, next(iter(book(rows).values())), rows[0])
    with store.engine.begin() as conn:
        objects.replace(conn, app, "task", dict(name="Check", metric=m.id))
    with pytest.raises(ValueError, match="dependency"):
        save(store, app, m, rows[0], remove=True)
    assert m.id in all_measures(store, app)


def test_contributors_include_transitive_inputs_and_stale_revisions(tmp_path):
    import json

    from dbvisual.app.measures import current_revisions, input_fields

    store = MetadataStore(tmp_path / "revision.db")
    aid = store.create_application("Rates")
    rows = sales()
    current = [save(store, aid, m, rows[0]) for m in book(rows).values()]
    catalog = all_measures(store, aid)
    rate = current[-1]
    result = evaluate(catalog, rate.id, rows, keys=["sale_id"])
    data = json.loads(result.export())
    assert sorted(data["included"]) == [[9], [10]]
    assert data["excluded"] == []
    assert input_fields(catalog, rate) == {
        "quantity",
        "unit_price_eur",
        "production_unit_cost_eur",
    }
    assert current_revisions(result, catalog)
    renamed = current[0].model_copy(update={"name": "renamed"})
    save(store, aid, renamed, rows[0])
    assert not current_revisions(result, all_measures(store, aid))
    store.engine.dispose()


def test_reopen_and_rename(tmp_path):
    store = MetadataStore(tmp_path / "m.db")
    app = store.create_application("Rates")
    rows = sales()
    current = [save(store, app, m, rows[0]) for m in book(rows).values()]
    first = current[0]
    save(store, app, first.model_copy(update={"name": "renamed"}), rows[0])
    with pytest.raises(ValueError, match="revision"):
        save(store, app, first, rows[0])
    with pytest.raises(ValueError):
        save(store, app, current[1], rows[0], remove=True)
    store.create_all()
    store.create_all()
    assert evaluate(all_measures(store, app), current[-1].id, rows).value == 37


@pytest.mark.parametrize("formula,expected", [("x", 4), ("1/x", 1)])
def test_count_agrees_in_row_group_and_lineage(formula, expected):
    rows = [{"x": x} for x in [4, None, "", "text", 0]]
    results = []
    for level, expression in (("row", formula), ("group", f"count({formula})")):
        m = Measure(name="Count", source="test", expression=expression, level=level,
                    operands=bind(expression, rows[0], {}), aggregation="count")
        results.append(evaluate({m.id: m}, m.id, rows))
    assert results[0].value == results[1].value == expected
    assert results[0].included == results[1].included
    assert len(results[0].included) == expected
