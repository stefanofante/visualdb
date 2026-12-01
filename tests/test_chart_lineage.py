from dbvisual.app.analysis.charts import build_plot
from dbvisual.app.analysis.dataset import ViewState, build_revision
from dbvisual.app.analysis.model import (
    AnalysisSpec,
    Chart,
    FieldRef,
    FormulaField,
    Series,
)
from dbvisual.app.components.chart_details import contributor_rows


def test_renamed_mean_retains_columns_contributors_null_and_sort_filter():
    rows = [
        {"id": 1, "department": "Sales", "duration_min": 10},
        {"id": 2, "department": "Sales", "duration_min": 20},
        {"id": 3, "department": "Sales", "duration_min": None},
    ]
    spec = AnalysisSpec(
        chart=Chart(
            type="column",
            x=FieldRef.source("department"),
            series=[
                Series(
                    name="Average time",
                    y=FieldRef.source("duration_min"),
                    aggregate="mean",
                )
            ],
        )
    )

    def plotted(view=None):
        view = view or ViewState()
        revision = build_revision(rows, list(rows[0]), key_fields=["id"], view=view)
        return revision, build_plot(
            revision, spec, source="Sheet: Observations", view=view
        )

    revision, plot = plotted()
    assert plot.table[0]["y"] == 15
    assert any(
        "mean(duration_min)" in line and "department" in line for line in plot.context
    )
    detail = contributor_rows(revision, plot.lineage[0])
    assert [r["duration_min"] for r in detail] == [10, 20, None]
    assert detail[2]["Contribution"] == "Excluded: NULL / missing value"
    revision2, plot2 = plotted(ViewState(sort=({"colId": "id", "sort": "desc"},)))
    assert {r["id"] for r in contributor_rows(revision2, plot2.lineage[0])} == {1, 2, 3}
    revision3, plot3 = plotted(
        ViewState(
            column_filters={
                "duration_min": {
                    "filterType": "number",
                    "type": "lessThan",
                    "filter": 20,
                }
            }
        )
    )
    assert plot3.table[0]["y"] == 10
    assert [r["id"] for r in contributor_rows(revision3, plot3.lineage[0])] == [1]
    assert plot.table[0]["y"] == 15 and revision.rows[1]["duration_min"] == 20


def test_calculated_point_retains_operands_and_expression():
    formula = FormulaField(
        id="f_value", name="revenue", expression="quantity * price", unit="EUR"
    )
    spec = AnalysisSpec(
        formulas=[formula],
        chart=Chart(
            type="scatter",
            x=FieldRef.source("id"),
            series=[Series(y=FieldRef.formula(formula.id))],
        ),
    )
    revision = build_revision(
        [{"id": 7, "quantity": 4, "price": 10}],
        ["id", "quantity", "price"],
        key_fields=["id"],
        formulas=[formula],
    )
    plot = build_plot(revision, spec)
    detail = contributor_rows(revision, plot.lineage[0])
    assert (detail[0]["quantity"], detail[0]["price"], detail[0]["revenue"]) == (
        4,
        10,
        40,
    )
    assert any("quantity * price" in line for line in plot.context)
