"""Commercial example: independent sales production costs and material purchases."""

from __future__ import annotations

from dbvisual.app.analysis.model import (
    AnalysisSpec,
    Axis,
    Chart,
    FieldRef,
    FormulaField,
    Labels,
    Series,
)
from dbvisual.app.query_builder import build_queryspec
from dbvisual.app.report_service import ReportParam, ReportSpec
from dbvisual.app.sheet_service import SheetSpec
from dbvisual.core.queryspec import Filter, Param
from dbvisual.notebook.document import Cell, Notebook

DISCOUNT_NOTEBOOK = "Discount impact"
SCHEMA = """
CREATE TABLE IF NOT EXISTS sale (
 sale_id INTEGER PRIMARY KEY, sale_date DATE NOT NULL, sales_area TEXT NOT NULL,
 product TEXT NOT NULL, category TEXT NOT NULL, quantity INTEGER NOT NULL,
 unit_price_eur NUMERIC(12,2) NOT NULL, production_unit_cost_eur NUMERIC(12,2) NOT NULL
);
CREATE TABLE IF NOT EXISTS purchase (
 purchase_id INTEGER PRIMARY KEY, purchase_date DATE NOT NULL, supplier TEXT NOT NULL,
 supplier_area TEXT NOT NULL, material TEXT NOT NULL, quantity INTEGER NOT NULL,
 unit_price_eur NUMERIC(12,2) NOT NULL
);
"""
SALES = [
    (1, "2026-01-10", "North", "Desk lamp", "Lighting", 6, 50, 30),
    (2, "2026-01-12", "South", "Desk lamp", "Lighting", 4, 50, 30),
    (3, "2026-02-05", "North", "Desk lamp", "Lighting", 8, 50, 30),
    (4, "2026-02-08", "South", "Office chair", "Furniture", 3, 100, 65),
    (5, "2026-02-15", "North", "Office chair", "Furniture", 2, 90, 65),
    (6, "2026-02-20", "South", "Outlet shelf", "Furniture", 2, 20, 30),
    (7, "2026-03-05", "North", "Desk lamp", "Lighting", 12, 48, 30),
    (8, "2026-03-10", "South", "Office chair", "Furniture", 5, 105, 66),
    (9, "2026-04-04", "North", "Desk lamp", "Lighting", 10, 100, 60),
    (10, "2026-04-06", "South", "Desk lamp", "Lighting", 1, 0, 30),
]
PURCHASES = [
    (1, "2026-01-04", "Metalworks", "North", "Steel", 10, 12),
    (2, "2026-01-06", "Bright parts", "South", "LED module", 20, 4),
    (3, "2026-02-02", "Timber mill", "East", "Wood", 15, 8),
    (4, "2026-02-12", "Metalworks", "North", "Steel", 12, 12),
    (5, "2026-03-02", "Timber mill", "East", "Wood", 20, 9),
]


def ensure_data(connection):
    """Add missing tables and product identities while preserving existing fields."""
    existing = {
        r[0]
        for r in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    for statement in SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)
    if "sale" not in existing:
        connection.executemany("INSERT INTO sale VALUES (?,?,?,?,?,?,?,?)", SALES)
    if "product_id" not in {
        r[1] for r in connection.execute("PRAGMA table_info(sale)")
    }:
        connection.execute("ALTER TABLE sale ADD COLUMN product_id INTEGER")
        # Only the distributed rows have known product identities. Keep personal
        # records distinct even when captions coincide.
        for sid, pid in enumerate(
            [101, 101, 101, 201, 201, 301, 101, 201, 102, 101], 1
        ):
            if "sale" in existing and sid > 8:
                continue
            connection.execute(
                "UPDATE sale SET product_id=? WHERE sale_id=? AND product=?",
                (pid, sid, SALES[sid - 1][3]),
            )
        connection.execute(
            "WITH numbered AS (SELECT sale_id, row_number() OVER (ORDER BY sale_id) AS n FROM sale) "
            "UPDATE sale SET product_id=-(SELECT n FROM numbered WHERE numbered.sale_id=sale.sale_id) "
            "WHERE product_id IS NULL"
        )
    if "purchase" not in existing:
        connection.executemany("INSERT INTO purchase VALUES (?,?,?,?,?,?,?)", PURCHASES)
    connection.execute(
        "INSERT OR IGNORE INTO demo_dataset VALUES ('sales','Sales, costs and margins','synthetic',"
        "'Sales revenue, attributed production cost, gross margin and separate material purchases in EUR.')"
    )


def sales_formulas():
    return [
        FormulaField(
            id="f_revenue",
            name="revenue_eur",
            expression="quantity * unit_price_eur",
            unit="EUR",
        ),
        FormulaField(
            id="f_cost",
            name="production_cost_eur",
            expression="quantity * production_unit_cost_eur",
            unit="EUR",
        ),
        FormulaField(
            id="f_margin",
            name="gross_margin_eur",
            expression="revenue_eur - production_cost_eur",
            unit="EUR",
        ),
        FormulaField(
            id="f_margin_pct",
            name="gross_margin_percent",
            expression="100 * gross_margin_eur / revenue_eur if revenue_eur else None",
            unit="%",
        ),
    ]


def definitions(connection_id, metadata):
    from dbvisual.demo.examples import Definition

    src = FieldRef.source
    formula = FieldRef.formula

    def query(table, date_column):
        spec = build_queryspec(
            metadata, table, list(metadata.tables[table].c.keys()), []
        )
        spec.params = [
            Param(
                name="period_start",
                label="Period start",
                type="date",
                default="2026-01-01",
            ),
            Param(
                name="period_end", label="Period end", type="date", default="2026-01-31"
            ),
        ]
        spec.filters = [
            Filter(
                column=next(c for c in spec.columns if c.name == date_column),
                op=op,
                param=param,
            )
            for op, param in [("ge", "period_start"), ("le", "period_end")]
        ]
        return spec

    sales_query = query("sale", "sale_date")
    revenue = AnalysisSpec(
        id="an_sales_revenue",
        name="Revenue by sales area",
        formulas=sales_formulas(),
        chart=Chart(
            type="pie",
            title="Revenue by sales area",
            x=src("sales_area"),
            y_axis=Axis(unit="EUR"),
            series=[
                Series(
                    id="s_revenue",
                    y=formula("f_revenue"),
                    aggregate="sum",
                    labels=Labels(
                        mode="all", content="category_value_percent", decimals=1
                    ),
                )
            ],
        ),
    )
    margin = AnalysisSpec(
        id="an_sales_margin",
        name="Gross margin by product",
        formulas=sales_formulas(),
        chart=Chart(
            type="column",
            title="Gross margin by product",
            x=src("product_id"),
            x_label=src("product"),
            y_axis=Axis(unit="EUR"),
            series=[Series(id="s_margin", y=formula("f_margin"), aggregate="sum")],
        ),
    )
    # Editable row formulas are display-only and distinct from analysis columns.
    sales_sheet = SheetSpec(
        connection_id=connection_id,
        spec=sales_query,
        formulas={
            "row_revenue_eur": "quantity * unit_price_eur",
            "row_cost_eur": "quantity * production_unit_cost_eur",
            "row_margin_eur": "row_revenue_eur - row_cost_eur",
        },
        analyses=[revenue, margin],
    )
    report_params = lambda q: [
        ReportParam(name=p.name, type=p.type, label=p.label, default=p.default)
        for p in q.params
    ]
    sales_report = ReportSpec(
        connection_id=connection_id,
        spec=sales_query,
        params=report_params(sales_query),
        analyses=[revenue.model_copy(deep=True), margin.model_copy(deep=True)],
    )
    purchase_query = query("purchase", "purchase_date")
    spending = AnalysisSpec(
        id="an_purchases",
        name="Purchases by supplier area",
        formulas=[
            FormulaField(
                id="f_spending",
                name="spending_eur",
                expression="quantity * unit_price_eur",
                unit="EUR",
            )
        ],
        chart=Chart(
            type="column",
            title="Purchases by supplier area",
            x=src("supplier_area"),
            y_axis=Axis(unit="EUR"),
            series=[Series(id="s_spending", y=formula("f_spending"), aggregate="sum")],
        ),
    )
    return [
        Definition("sales_sheet", "sheet", "Sales, costs and margins", sales_sheet),
        Definition(
            "sales_input",
            "report",
            "Sales notebook input",
            ReportSpec(
                connection_id=connection_id,
                spec=build_queryspec(
                    metadata, "sale", list(metadata.tables["sale"].c.keys()), []
                ),
            ),
        ),
        Definition("sales_report", "report", "Sales and gross margins", sales_report),
        Definition(
            "sales_form_source",
            "report",
            "Sales and margins source",
            ReportSpec(
                connection_id=connection_id,
                spec=build_queryspec(
                    metadata, "sale", list(metadata.tables["sale"].c.keys()), []
                ),
                analyses=[revenue.model_copy(deep=True), margin.model_copy(deep=True)],
            ),
        ),
        Definition(
            "purchases_sheet",
            "sheet",
            "Material purchases",
            SheetSpec(
                connection_id=connection_id, spec=purchase_query, analyses=[spending]
            ),
        ),
        Definition(
            "purchases_report",
            "report",
            "Purchases by supplier area",
            ReportSpec(
                connection_id=connection_id,
                spec=purchase_query,
                params=report_params(purchase_query),
                analyses=[spending.model_copy(deep=True)],
            ),
        ),
    ]


def sales_form(connection_id, metadata, source_id):
    """An ordinary editable definition using the existing commercial formulas."""
    from dbvisual.app.form_service import FormElement, FormSpec

    blocks = ["revenue", "cost", "margin", "margin_chart", "sales_detail"]
    common = {"source_definition_id": source_id, "analysis_id": "an_sales_margin"}
    return FormSpec(
        connection_id=connection_id,
        spec=build_queryspec(
            metadata, "sale", list(metadata.tables["sale"].c.keys()), []
        ),
        mode="results",
        layout=[
            FormElement(id="heading", kind="section", label="Sales and margins", row=0),
            FormElement(
                id="start",
                kind="filter",
                label="Period start",
                field="sale_date",
                filter_type="date",
                filter_operator="ge",
                default="2026-01-01",
                row=1,
                width=4,
                targets=blocks,
            ),
            FormElement(
                id="end",
                kind="filter",
                label="Period end",
                field="sale_date",
                filter_type="date",
                filter_operator="le",
                default="2026-01-31",
                row=1,
                column=4,
                width=4,
                targets=blocks,
            ),
            FormElement(
                id="area",
                kind="filter",
                label="Sales area",
                field="sales_area",
                filter_type="choice",
                default="",
                row=1,
                column=8,
                width=4,
                targets=blocks,
            ),
            FormElement(
                id="revenue",
                kind="summary",
                label="Revenue (EUR)",
                field="revenue_eur",
                row=2,
                width=4,
                **common,
            ),
            FormElement(
                id="cost",
                kind="summary",
                label="Production cost (EUR)",
                field="production_cost_eur",
                row=2,
                column=4,
                width=4,
                **common,
            ),
            FormElement(
                id="margin",
                kind="summary",
                label="Gross margin (EUR)",
                field="gross_margin_eur",
                indicator={"display": "kpi", "unit": "EUR", "precision": 2},
                row=2,
                column=8,
                width=4,
                **common,
            ),
            FormElement(
                id="margin_chart",
                kind="chart",
                label="Gross margin by product",
                row=3,
                **common,
            ),
            FormElement(
                id="sales_detail", kind="table", label="Sales detail", row=4, **common
            ),
        ],
    )


CONFIG = """# Change these choices, then Run all. Opening this notebook executes nothing.
discount = 0.10
period_start = "2026-01-01"
period_end = "2026-01-31"
sales_area = "All"
"""
CALCULATE = """from decimal import Decimal, ROUND_CEILING
from collections import defaultdict
from datetime import date

data = dbv.read("all")
selected = [dict(r) for r in data if period_start <= str(r["sale_date"]) <= period_end
            and (sales_area == "All" or r["sales_area"] == sales_area)]
d = Decimal(str(discount))
if not 0 <= d <= 1:
    raise ValueError("Discount must be between 0 and 1")
groups = defaultdict(list)
for row in selected:
    groups[row.get("product_id") if row.get("product_id") is not None else -row["sale_id"]].append(row)
impact = []
for product_id, rows in groups.items():
    product = rows[0]["product"]
    quantity = sum(Decimal(str(r["quantity"])) for r in rows)
    revenue = sum(Decimal(str(r["quantity"])) * Decimal(str(r["unit_price_eur"])) for r in rows)
    cost = sum(Decimal(str(r["quantity"])) * Decimal(str(r["production_unit_cost_eur"])) for r in rows)
    margin = revenue - cost
    discounted_revenue = revenue * (1-d)
    discounted_margin = discounted_revenue - cost
    unit_margin = discounted_margin / quantity if quantity else Decimal(0)
    if margin <= 0:
        state = "Already loss-making before discount" if margin < 0 else "Initially at break-even"
        total = extra = None
    elif unit_margin <= 0:
        state = "Margin cannot be recovered by increasing volume"
        total = extra = None
    else:
        state = "Recoverable"
        total = int((margin / unit_margin).to_integral_value(rounding=ROUND_CEILING))
        extra = max(0, total - int(quantity))
    impact.append(dict(product=product, product_id=product_id, item=f"{product} · {product_id}", quantity=quantity, revenue_eur=revenue,
        discounted_margin_pct=100*discounted_margin/discounted_revenue if discounted_revenue else None,
        production_cost_eur=cost, gross_margin_eur=margin, discounted_revenue_eur=discounted_revenue,
        discounted_margin_eur=discounted_margin, discounted_unit_margin_eur=unit_margin,
        required_total_units=total, additional_units=extra, status=state,
        discount_percent=d*100, period=period_start+" to "+period_end, sales_area=sales_area,
        sale_ids=", ".join(str(r["sale_id"]) for r in rows)))
impact.sort(key=lambda r: (r["additional_units"] is None, -(r["additional_units"] or 0), r["product"]))
print("Assumption: additional units use the same quantity-weighted discounted price and production cost as the selected product and period.")
print("Inputs: sale_id, sale_date, sales_area, product, quantity, unit_price_eur, production_unit_cost_eur; revision", data.revision)
"""
PUBLISH = """context = f"discount {discount:.0%} · {period_start} to {period_end} · area {sales_area}"
links = [[key for key, row in zip(data.keys, data) if str(row["sale_id"]) in result["sale_ids"].split(", ") and row in selected] for result in impact]
dbv.publish("Discount impact by product", impact, source=data, row_keys=links)
dbv.publish("Additional units needed to maintain gross margin",
            impact, x="item", y="additional_units", kind="bar", source=data, row_keys=links,
            title="Additional units needed to maintain gross margin — " + context)
dbv.publish("Sales rows used — " + context, selected)
if impact:
    dbv.publish("Discounted revenue", impact, x="item", y="discounted_revenue_eur", kind="column",source=data,row_keys=links)
    dbv.publish_scalar("Discounted margin", sum(r["discounted_margin_eur"] for r in impact),unit="EUR",source=data)
for row in impact:
    if row["additional_units"] is None:
        print(row["product"] + ": " + row["status"])
"""


def discount_notebook(report_id):
    return Notebook(
        source={"kind": "report", "definition_id": report_id},
        cells=[
            Cell(
                kind="markdown",
                source="# Discount impact\nHow many more units maintain gross margin after a discount?\nChange the first Python cell and Run all. Additional units keep the period's weighted average price and cost. Purchases are not deducted again.",
            ),
            Cell(source=CONFIG),
            Cell(source=CALCULATE),
            Cell(source=PUBLISH),
        ],
    )
