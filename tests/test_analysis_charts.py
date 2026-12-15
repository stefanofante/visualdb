"""What the analysis chart draws, checked on the built option and its data table.

Covers LA-04 (types, axes), LA-07 (trends on the points shown), LA-08
(uncertainty) and LA-09 (labels pinned to data keys).
"""

from __future__ import annotations

from datetime import date

import pytest

from dbvisual.app.analysis.charts import build_plot
from dbvisual.app.analysis.dataset import ViewState, build_revision
from dbvisual.app.analysis.model import (
    AnalysisSpec,
    Axis,
    Chart,
    Elements,
    FieldRef,
    FormulaField,
    LabelPin,
    Labels,
    Series,
    Trend,
    Uncertainty,
)

SALES = [
    {"id": 1, "region": "North", "month": 1, "amount": 10, "cost": 4},
    {"id": 2, "region": "South", "month": 1, "amount": 30, "cost": 9},
    {"id": 3, "region": "North", "month": 2, "amount": 20, "cost": 5},
    {"id": 4, "region": "East", "month": 2, "amount": 40, "cost": None},
]
FIELDS = ["id", "region", "month", "amount", "cost"]


def _plot(rows, chart: Chart, fields=FIELDS, formulas=None, view=None, name="A"):
    analysis = AnalysisSpec(name=name, chart=chart, formulas=formulas or [])
    revision = build_revision(
        rows, fields, key_fields=["id"], formulas=analysis.formulas, view=view
    )
    return build_plot(revision, analysis)


def _series(plot, index=0):
    return plot.option["series"][index]


def test_column_chart_sums_by_category_in_result_order() -> None:
    chart = Chart(
        type="column",
        x=FieldRef.source("region"),
        series=[Series(y=FieldRef.source("amount"))],
    )
    plot = _plot(SALES, chart)
    assert plot.option["xAxis"]["data"] == ["North", "South", "East"]
    assert [d["value"] for d in _series(plot)["data"]] == [
        [0, 30.0],
        [1, 30.0],
        [2, 40.0],
    ]
    assert [(r["x"], r["y"], r["n"]) for r in plot.table] == [
        ("North", 30.0, 2),
        ("South", 30.0, 1),
        ("East", 40.0, 1),
    ]
    # The editor's sort decides the category order.
    resorted = _plot(
        SALES, chart, view=ViewState(sort=({"colId": "amount", "sort": "desc"},))
    )
    assert resorted.option["xAxis"]["data"] == ["East", "South", "North"]


def test_horizontal_bars_swap_the_axes_and_split_makes_series() -> None:
    chart = Chart(
        type="bar",
        x=FieldRef.source("region"),
        split_by=FieldRef.source("month"),
        series=[Series(y=FieldRef.source("amount"), aggregate="mean")],
    )
    plot = _plot(SALES, chart)
    assert (
        plot.option["yAxis"]["type"] == "category"
        and plot.option["xAxis"]["type"] == "value"
    )
    assert [s["name"] for s in plot.option["series"]] == [
        "mean of amount · 1",
        "mean of amount · 2",
    ]
    assert _series(plot)["data"][0]["value"] == [10.0, 0]  # [value, category index]


def test_pie_needs_one_non_negative_series_with_a_positive_total() -> None:
    chart = Chart(
        type="pie",
        x=FieldRef.source("region"),
        series=[
            Series(
                id="s_a",
                y=FieldRef.source("amount"),
                labels=Labels(mode="all", content="percent"),
            ),
            Series(id="s_c", y=FieldRef.source("cost")),
        ],
    )
    plot = _plot(SALES, chart)
    assert plot.pie_choices == [("s_a", "amount"), ("s_c", "cost")]
    data = _series(plot)["data"]
    assert [(d["name"], d["value"]) for d in data] == [
        ("North", 30.0),
        ("South", 30.0),
        ("East", 40.0),
    ]
    assert [d["label"]["formatter"] for d in data] == ["30.0%", "30.0%", "40.0%"]
    assert [r["share"] for r in plot.table] == [0.3, 0.3, 0.4]
    chart.pie_series = "s_c"
    assert _series(_plot(SALES, chart))["name"] == "cost"

    negative = [
        dict(r, amount=-r["amount"] if r["id"] == 1 else r["amount"]) for r in SALES[:2]
    ]
    assert (
        "cannot show negative values"
        in _plot(negative, chart.model_copy(update={"pie_series": "s_a"})).empty_reason
    )
    zero = [dict(r, amount=0) for r in SALES]
    assert (
        "total"
        in _plot(zero, chart.model_copy(update={"pie_series": "s_a"})).empty_reason
    )


def test_line_on_a_numeric_axis_keeps_real_spacing_and_fits_the_trend() -> None:
    rows = [
        {"id": i, "x": x, "y": y} for i, (x, y) in enumerate([(4, 9), (1, 3), (2, 5)])
    ]
    chart = Chart(
        type="line",
        x=FieldRef.source("x"),
        series=[Series(y=FieldRef.source("y"), trend=Trend(kind="linear"))],
    )
    plot = _plot(rows, chart, fields=["id", "x", "y"])
    assert plot.option["xAxis"]["type"] == "value"
    # Points are ordered by X whatever the row order, at their true positions.
    assert [d["value"] for d in _series(plot)["data"]] == [
        [1.0, 3.0],
        [2.0, 5.0],
        [4.0, 9.0],
    ]
    trend = plot.option["series"][1]
    assert trend["name"] == "y trend" and trend["data"][0] == pytest.approx([1, 3])
    assert trend["data"][-1] == pytest.approx([4, 9])
    note = next(n for n in plot.notes if "trend" in n)
    assert "raw observations" in note and "y = 2 x + 1" in note and "n = 3" in note
    assert plot.option["dataZoom"]  # zoom is available on value axes

    off = chart.model_copy(update={"elements": Elements(trend=False)})
    assert len(_plot(rows, off, fields=["id", "x", "y"]).option["series"]) == 1


def test_trend_on_categories_is_explained_and_moving_average_allowed() -> None:
    chart = Chart(
        type="column",
        x=FieldRef.source("region"),
        series=[Series(y=FieldRef.source("amount"), trend=Trend(kind="linear"))],
    )
    assert any("numeric or date X axis" in n for n in _plot(SALES, chart).notes)
    chart.series[0].trend = Trend(kind="moving_average", period=2)
    plot = _plot(SALES, chart)
    assert plot.option["series"][1]["data"] == [[1, 30.0], [2, 35.0]]
    assert any(
        "grouped observations" in n and "moving average of 2" in n for n in plot.notes
    )


def test_dates_use_elapsed_time_with_a_stated_origin() -> None:
    rows = [
        {"id": 1, "day": date(2026, 1, 1), "price": 10.0},
        {"id": 2, "day": date(2026, 1, 3), "price": 14.0},
        {"id": 3, "day": date(2026, 1, 11), "price": 30.0},
    ]
    chart = Chart(
        type="line",
        x=FieldRef.source("day"),
        series=[
            Series(
                y=FieldRef.source("price"),
                trend=Trend(kind="linear"),
                labels=Labels(mode="last", decimals=1),
            )
        ],
        y_axis=Axis(unit="EUR"),
    )
    plot = _plot(rows, chart, fields=["id", "day", "price"])
    assert plot.option["xAxis"]["type"] == "time"
    xs = [d["value"][0] for d in _series(plot)["data"]]
    assert (xs[2] - xs[1]) == 4 * (xs[1] - xs[0])  # irregular intervals kept
    note = next(n for n in plot.notes if "trend" in n)
    assert "y = 2 x + 10" in note and "days since 2026-01-01" in note
    assert _series(plot)["data"][-1]["label"]["formatter"] == "30.0 EUR"
    assert plot.option["yAxis"]["name"] == "price (EUR)"


def test_replicate_error_bars_for_the_t20_reference() -> None:
    rows = [
        {"id": 1, "band": 500, "t20": 0.80},
        {"id": 2, "band": 500, "t20": 0.84},
        {"id": 3, "band": 500, "t20": 0.88},
        {"id": 4, "band": 1000, "t20": 0.70},
    ]
    chart = Chart(
        type="line",
        x=FieldRef.source("band"),
        x_axis=Axis(log=True, unit="Hz"),
        y_axis=Axis(unit="s"),
        series=[Series(y=FieldRef.source("t20"), uncertainty=Uncertainty(kind="sd"))],
    )
    plot = _plot(rows, chart, fields=["id", "band", "t20"])
    assert plot.option["xAxis"]["type"] == "log"
    assert [d["value"] for d in _series(plot)["data"]] == [
        pytest.approx([500, 0.84]),
        pytest.approx([1000, 0.70]),
    ]
    bars = plot.option["series"][1]
    assert bars["type"] == "custom" and bars["data"] == [
        pytest.approx([500, 0.80, 0.88])
    ]
    assert any("sample standard deviation" in n for n in plot.notes)
    # The single replicate keeps its point and says why it has no bar.
    assert any(
        "1 point(s) without an interval (a single replicate has no dispersion)" in n
        for n in plot.notes
    )
    first = plot.table[0]
    assert (first["n"], first["lower"], first["upper"]) == (
        3,
        pytest.approx(0.80),
        pytest.approx(0.88),
    )

    chart.series[0].uncertainty = Uncertainty(kind="ci", band=True)
    band = _plot(rows, chart, fields=["id", "band", "t20"])
    assert [s["name"] for s in band.option["series"]].count("mean of t20 band") == 2
    assert any("95% confidence interval" in n for n in band.notes)


def test_scatter_has_independent_x_and_y_uncertainty() -> None:
    rows = [
        {"id": 1, "x": 1.0, "y": 2.1, "ux": 0.1, "lo": 1.9, "hi": 2.4},
        {"id": 2, "x": 2.0, "y": 3.9, "ux": None, "lo": 3.5, "hi": 4.2},
    ]
    chart = Chart(
        type="scatter",
        x=FieldRef.source("x"),
        x_uncertainty=Uncertainty(kind="column", minus=FieldRef.source("ux")),
        series=[
            Series(
                y=FieldRef.source("y"),
                uncertainty=Uncertainty(
                    kind="bounds",
                    lower=FieldRef.source("lo"),
                    upper=FieldRef.source("hi"),
                ),
            )
        ],
    )
    plot = _plot(rows, chart, fields=["id", "x", "y", "ux", "lo", "hi"])
    y_bars, x_bars = plot.option["series"][1], plot.option["series"][2]
    assert y_bars["data"] == [[1.0, 1.9, 2.4], [2.0, 3.5, 4.2]]
    assert x_bars["data"] == [pytest.approx([2.1, 0.9, 1.1])]  # missing ux is not zero
    assert plot.table[0]["key"] == "[1]"  # raw points keep their row key
    category = chart.model_copy(update={"x": FieldRef.source("id")})
    assert _plot(
        [dict(r, id=str(r["id"])) for r in rows],
        category,
        fields=["id", "x", "y", "ux", "lo", "hi"],
    ).empty_reason


def test_histogram_bins_total_the_valid_inputs() -> None:
    rows = [{"id": i, "v": v} for i, v in enumerate([1, 2, 2, 3, 9, 10, None, "x"])]
    chart = Chart(
        type="histogram",
        bins=3,
        series=[Series(y=FieldRef.source("v"))],
        x_axis=Axis(unit="mm"),
    )
    plot = _plot(rows, chart, fields=["id", "v"])
    assert [point["value"] for point in _series(plot)["data"]] == [4, 0, 2]
    assert sum(point["value"] for point in _series(plot)["data"]) == 6
    assert plot.option["xAxis"]["data"] == ["[1, 4)", "[4, 7)", "[7, 10]"]
    assert plot.table[1] == {
        "series": "v",
        "bin": "[4, 7)",
        "lower": 4.0,
        "upper": 7.0,
        "count": 0,
    }
    assert any("6 valid value(s) in 3 bin(s) of width 3 mm" in n for n in plot.notes)
    assert any("2 missing or non-numeric" in n for n in plot.notes)


def test_log_axis_identifies_non_positive_values() -> None:
    rows = [
        {"id": i, "f": f, "level": level}
        for i, (f, level) in enumerate([(100, 5), (200, 0), (400, -3), (800, 7)])
    ]
    chart = Chart(
        type="line",
        x=FieldRef.source("f"),
        y_axis=Axis(log=True),
        series=[Series(y=FieldRef.source("level"))],
    )
    plot = _plot(rows, chart, fields=["id", "f", "level"])
    assert len(_series(plot)["data"]) == 2
    assert any(
        "2 non-positive value(s) cannot be shown on a logarithmic axis" in n
        for n in plot.notes
    )


def test_pinned_label_follows_its_row_through_sort_and_filter() -> None:
    rows = [{"id": i, "x": float(i), "y": float(10 * i)} for i in range(1, 6)]
    chart = Chart(
        type="scatter",
        x=FieldRef.source("x"),
        series=[
            Series(
                y=FieldRef.source("y"),
                labels=Labels(mode="pinned", pins=[LabelPin(key="[4]", dx=12, dy=-8)]),
            )
        ],
    )
    fields = ["id", "x", "y"]

    def labelled(plot):
        return [(d["value"], d["label"]) for d in _series(plot)["data"] if "label" in d]

    assert labelled(_plot(rows, chart, fields=fields)) == [
        ([4.0, 40.0], {"show": True, "formatter": "40", "offset": [12, -8]})
    ]
    # Reordering the rows cannot hand the label to another record.
    flipped = _plot(
        rows,
        chart,
        fields=fields,
        view=ViewState(sort=({"colId": "y", "sort": "desc"},)),
    )
    assert labelled(flipped)[0][0] == [4.0, 40.0]
    # Filtered out: no label. Back in: the label returns with its offset.
    gone = _plot(
        rows,
        chart,
        fields=fields,
        view=ViewState(
            column_filters={
                "y": {"filterType": "number", "type": "lessThan", "filter": 35}
            }
        ),
    )
    assert labelled(gone) == []
    assert labelled(_plot(rows, chart, fields=fields))[0][1]["offset"] == [12, -8]


def test_calculated_columns_can_be_axes_and_empty_scope_is_explained() -> None:
    formulas = [
        FormulaField(id="f_m", name="margin", expression="amount - cost", unit="EUR")
    ]
    chart = Chart(
        type="column",
        x=FieldRef.source("region"),
        series=[Series(y=FieldRef.formula("f_m"), aggregate="sum")],
    )
    plot = _plot(SALES, chart, formulas=formulas)
    # East has a missing cost: its margin is missing, so the group has no value.
    assert [(r["x"], r["y"]) for r in plot.table] == [("North", 21.0), ("South", 21.0)]
    assert _series(plot)["name"] == "sum of margin"

    nothing = _plot(SALES, chart, formulas=formulas, view=ViewState(search="nowhere"))
    assert nothing.empty_reason.startswith("No rows in this scope")
    assert (
        _plot(SALES, Chart(type="column")).empty_reason
        == "Choose a value field to chart."
    )
