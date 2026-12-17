import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from dbvisual.app.dashboard import link_values, periods, select
from dbvisual.app.form_service import FormElement
from dbvisual.app.indicators import Indicator, measure
from dbvisual.app.measures import Measure, bind, evaluate


@pytest.mark.parametrize(
    ("expression", "rate"),
    [
        ("(sum(done)/sum(total))*100", 45),
        ("100.0  *  (sum(done)/sum(total))", 45),
        ("sum(done)*100/sum(total)", 45),
        ("sum(done)/sum(total)", "0.45"),
    ],
)
def test_direct_ratio_discloses_bases(expression, rate):
    from decimal import Decimal

    data = [
        {"date": "2026-03", "done": 3, "total": 10},
        {"date": "2026-04", "done": 5, "total": 40},
        {"date": "2026-04", "done": 40, "total": 60},
    ]
    metric = Measure(
        name="Yield",
        source="sample",
        level="group",
        expression=expression,
        operands=bind(expression, data[0], {}),
    )
    book = {metric.id: metric}
    control = FormElement(
        id="ratio",
        kind="summary",
        field="done",
        indicator=Indicator(previous=True, comparison="calendar", period="date"),
    )
    reading = measure(
        control,
        data,
        catalog=book,
        metric=metric,
        evaluator=lambda rows: evaluate(book, metric.id, rows).value,
    )
    assert reading.value == Decimal(rate) and reading.points_delta == 15
    assert [(item["previous"], item["current"]) for item in reading.bases] == [
        (3, 45),
        (10, 100),
    ]


def test_contributions_and_ratios():
    with sqlite3.connect(
        Path("dbvisual/demo/assets/DBVisual_Demo.sqlite").resolve().as_uri()
        + "?mode=ro",
        uri=True,
    ) as db:
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("select * from sale")]
    b = {}
    for name, e in [
        ("sales", "quantity * unit_price_eur"),
        ("cost", "quantity * production_unit_cost_eur"),
        ("margin", "sales - cost"),
        ("rate", "100 * sum(margin) / sum(sales)"),
    ]:
        m = Measure(
            name=name,
            source="s",
            level="group" if name == "rate" else "row",
            expression=e,
            operands=bind(e, rows[0], b),
        )
        b[m.id] = m
    settings = Indicator(
        previous=True, comparison="calendar", period="sale_date", by="product_id"
    )
    control = FormElement(
        id="margin", kind="summary", field="quantity", indicator=settings
    )

    def calc(index, partial=False):
        metric = list(b.values())[index]
        return measure(
            control,
            rows,
            catalog=b,
            metric=metric,
            evaluator=lambda records: evaluate(b, metric.id, records).value,
            partial=partial,
        )

    r = calc(2)
    assert (r.reference, r.value, r.delta) == (411, 370, -41)
    assert {a["key"]: a["delta"] for a in r.contributions} == {
        101: -246,
        201: -195,
        102: 400,
    }
    assert [a["key"] for a in r.contributions] == [102, 101, 201]
    assert not calc(2, True).contributions
    rate = calc(3)
    assert rate.value == 37 and rate.points_delta == rate.delta
    assert {p["key"]: p["current"] for p in rate.bases} == {
        "margin": 370,
        "sales": 1000,
    }


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("available", 4), ("calendar", None), ("year", 1), ("range", 4)],
)
def test_comparison_modes(mode, expected):
    settings = Indicator(
        previous=True,
        period="date",
        comparison=mode,
        reference_from="2025-01",
        reference_to="2025-01",
    )
    a, b, _, coverage = periods(
        settings,
        [
            {"date": "2024-03", "n": 1},
            {"date": "2025-01", "n": 4},
            {"date": "2025-03", "n": 7},
        ],
    )
    assert a[0]["n"] == 7
    assert (b[0]["n"] if b else None) == expected
    assert bool(coverage) == (expected is None)


def test_chart_filter_during_refresh_discards_superseded_read(monkeypatch):
    import asyncio

    from dbvisual.app.components import form_canvas

    async def scenario():
        visible = SimpleNamespace(
            element=FormElement(
                id="area",
                kind="chart",
                link_field="code",
                link_targets={"margin": "id", "detail": "id"},
            ),
            plot=SimpleNamespace(lineage=[{"indexes": [0]}]),
            revision=SimpleNamespace(rows=[{"code": 1}]),
            indexes=None,
        )
        view = form_canvas.ResultForm.__new__(form_canvas.ResultForm)
        view.model = view.state = view.publication = None
        view.inputs = {}
        view.elements = []
        view.results = [visible]
        view.selection_history = []
        view.selections = {}
        view.last = ""
        view.stale = view.busy = view.pending = False
        view.status = view.error = SimpleNamespace(set_text=lambda _: None)
        view.inactive = lambda: False
        rendered = []
        view.render = lambda: rendered.append(view.results)
        reads = []
        reading = asyncio.Event()
        resume = asyncio.Event()

        async def load(fn, model, values, state, token, selections):
            reads.append(selections)
            reading.set()
            await resume.wait()
            return [selections]

        monkeypatch.setattr(form_canvas.run, "io_bound", load)
        refresh = asyncio.create_task(view.refresh())
        await asyncio.wait_for(reading.wait(), timeout=3)
        await view.select_point(visible, 0)
        resume.set()
        await refresh
        filtered = {"area": {"margin": ("id", [1]), "detail": ("id", [1])}}
        assert reads == [{}, filtered]
        assert rendered == [[filtered]]
        assert not view.stale and not view.busy
        await view.select_point(visible, 0)
        assert len(reads) == 2
        await view.undo_links()
        assert rendered[-1] == [{}]

    asyncio.run(scenario())


def test_refresh_preserves_focused_selection_controls(monkeypatch):
    from unittest.mock import MagicMock

    from dbvisual.app.components import form_canvas

    controls = MagicMock()
    monkeypatch.setattr(form_canvas, "ui", controls)
    form = form_canvas.ResultForm.__new__(form_canvas.ResultForm)
    form._displayed_selections = None
    form.selection_panel = MagicMock()
    form.selections = {"area": {"detail": ("code", [1])}}
    form.selection_history = [{}]
    form.render_selections()
    form.render_selections()
    form.selection_panel.clear.assert_called_once()
    assert controls.button.call_count == 2
    # True and 1 compare equal in Python but represent different typed keys.
    form.selections = {"area": {"detail": ("code", [True])}}
    form.render_selections()
    assert form.selection_panel.clear.call_count == 2
    assert controls.button.call_count == 4


def test_link_typed_keys():
    e = FormElement(
        id="a", kind="chart", link_field="code", link_targets={"target": "id"}
    )
    r = SimpleNamespace(
        element=e,
        plot=SimpleNamespace(lineage=[{"indexes": [0]}]),
        revision=SimpleNamespace(rows=[{"code": 1}]),
        indexes=None,
    )
    assert select(
        [{"id": "1"}, {"id": 1}, {"id": True}], {"a": link_values(r, 0)["target"]}
    ) == [{"id": 1}]


def test_truncated_period_cannot_claim_a_change():
    element = FormElement(id="volume", kind="summary", field="amount", aggregation="sum",
                          indicator=Indicator(previous=True, comparison="calendar", period="date"))
    rows = [{"date": "2026-03", "amount": 411}, {"date": "2026-04", "amount": 370}]
    partial = measure(element, rows, partial=True)
    assert partial.value == 370 and partial.coverage == "partial"
    assert partial.reference is partial.delta is partial.percent is None
    complete = measure(element, rows)
    assert complete.delta == -41 and round(float(complete.percent), 2) == -9.98


def test_joined_row_cannot_contribute_twice_through_distinct_chart_categories():
    from dbvisual.app.analysis.dataset import build_revision
    from dbvisual.app.analysis.model import AnalysisSpec, Chart, FieldRef
    from dbvisual.app.dashboard import measured_series

    rows = [{"id": 7, "area": zone, "amount": 100} for zone in ("A", "B")]
    chart = AnalysisSpec(chart=Chart(x=FieldRef.source("area")))
    m = Measure(source="orders", name="Margin", expression="amount",
                operands=bind("amount", rows[0], {}))

    def plot(keys):
        data = build_revision(rows, list(rows[0]), key_fields=keys)
        return measured_series({m.id: m}, m, chart, data)

    with pytest.raises(ValueError, match="grain"):
        plot(["id"])
    assert plot(["id", "area"])[2] == [[0], [1]]
