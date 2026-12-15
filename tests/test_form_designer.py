"""Visual layouts preserve legacy fields and connect blocks to stable sources."""

import pytest
from pydantic import ValidationError

from dbvisual.app.form_service import FieldConfig, FormSpec
from dbvisual.core.queryspec import Column, QuerySpec

from tests.test_demo import installed  # noqa: F401
from tests.test_ui_pages import user_data  # noqa: F401


def model(**kwargs):
    return FormSpec(
        connection_id=1,
        spec=QuerySpec(
            main_table="item",
            columns=[
                Column(table="item", name="name", alias="name"),
                Column(table="item", name="qty", alias="qty"),
            ],
        ),
        **kwargs,
    )


def test_legacy_form_layout_roundtrip_preserves_every_field_setting():
    from dbvisual.app.form_layout_service import effective_layout

    original = model(
        fields=[
            FieldConfig(
                field="name",
                label="Name",
                layout_row=2,
                width=7,
                rule={"required": True},
                input="dropdown",
                available={
                    "source": "manual",
                    "items": [{"value": "A", "label": "Alpha"}],
                },
                read_only=True,
            ),
            FieldConfig(
                field="qty", label="Quantity", layout_row=2, width=5, default=3
            ),
        ]
    )
    before = original.to_json()
    layout = effective_layout(original)
    assert [(e.field, e.row, e.column, e.width) for e in layout] == [
        ("name", 0, 0, 7),
        ("qty", 0, 7, 5),
    ]
    assert original.to_json() == before
    assert FormSpec.from_json(before).fields == original.fields


def test_layout_edits_are_detached_and_do_not_need_row_numbers():
    from dbvisual.app.form_layout_service import (
        add_element,
        move_element,
        effective_layout,
    )

    original = model(fields=[FieldConfig(field="name"), FieldConfig(field="qty")])
    draft = original.model_copy(deep=True)
    draft.layout = effective_layout(draft)
    draft.layout[0].width = 6
    move_element(draft, draft.layout[1].id, row=0, column=6, width=6)
    assert [(e.field, e.row, e.column, e.width) for e in draft.layout] == [
        ("name", 0, 0, 6),
        ("qty", 0, 6, 6),
    ]
    add_element(draft, "section", label="Details")
    assert original.layout is None
    assert len(draft.layout) == 3


def test_layout_rejects_duplicate_ids_and_invalid_filter_targets():
    from dbvisual.app.form_service import FormElement

    element = FormElement(id="same", kind="field", field="name")
    with pytest.raises(ValidationError, match="unique"):
        model(layout=[element, element])
    with pytest.raises(ValidationError, match="target"):
        model(
            layout=[
                FormElement(
                    id="filter", kind="filter", field="name", targets=["absent"]
                )
            ]
        )


def test_filters_use_canonical_dates_and_do_not_follow_ui_language():
    from dbvisual.app.form_layout_service import filter_rows
    from dbvisual.app.form_service import FormElement

    filters = [
        FormElement(
            id="start",
            kind="filter",
            field="day",
            filter_operator="ge",
            filter_type="date",
        ),
        FormElement(id="area", kind="filter", field="area"),
    ]
    rows = [
        {"day": "2026-03-04", "area": "North", "amount": "12.50"},
        {"day": "2026-04-03", "area": "South", "amount": "14.75"},
    ]
    assert filter_rows(rows, filters, {"start": "2026-03-01", "area": "North"}) == [
        rows[0]
    ]
    with pytest.raises(ValueError):
        filter_rows(rows, filters, {"start": "03/04/2026"})


def test_legacy_long_and_quoted_identifiers_remain_unchanged():
    from dbvisual.app.form_layout_service import effective_layout

    name = "x" * 128 + ' "quoted field"'
    form = FormSpec(
        connection_id=1,
        spec=QuerySpec(
            main_table="item", columns=[Column(table="item", name=name, alias=name)]
        ),
        fields=[FieldConfig(field=name)],
    )
    original = form.to_json()
    element = effective_layout(form)[0]
    assert element.field == name and element.id == "field:" + name
    assert form.to_json() == original


def test_sample_form_filter_totals_and_chart_match_independent_sql(installed):
    import sqlite3
    from decimal import Decimal
    from dbvisual.app.state import get_state
    from dbvisual.app.form_layout_service import load_result_blocks

    state = get_state()
    row = state.store.get_definition(installed.definitions["sales_form"])
    form = FormSpec.from_json(row["queryspec_json"])
    assert form.mode == "results"
    connection = sqlite3.connect(installed.path)
    area = connection.execute(
        "SELECT sales_area FROM sale ORDER BY sales_area LIMIT 1"
    ).fetchone()[0]
    values = {"start": "2026-01-01", "end": "2026-02-28", "area": area}
    reference = connection.execute(
        "SELECT SUM(quantity*unit_price_eur), SUM(quantity*production_unit_cost_eur), SUM(quantity*(unit_price_eur-production_unit_cost_eur)), COUNT(*) FROM sale WHERE sale_date BETWEEN ? AND ? AND sales_area=?",
        tuple(values.values()),
    ).fetchone()
    results = {r.element.id: r for r in load_result_blocks(form, values, state)}
    for key, expected in zip(["revenue", "cost", "margin"], reference[:3]):
        assert float(results[key].value) == pytest.approx(expected)
    assert len(results["sales_detail"].rows) == reference[3]
    assert all(r["sales_area"] == area for r in results["sales_detail"].rows)
    chart = results["margin_chart"]
    assert chart.plot is not None
    assert sum(
        Decimal(str(p["value"][-1] if isinstance(p["value"], list) else p["value"]))
        for series in chart.plot.option["series"]
        for p in series["data"]
    ) == pytest.approx(Decimal(str(reference[2])))
    assert len({id(r.all_rows) for r in results.values()}) == 1
    connection.close()


def test_layout_collision_cascades_and_keeps_visual_reading_order():
    from dbvisual.app.form_layout_service import move_element
    from dbvisual.app.form_service import FormElement

    form = model(
        layout=[
            FormElement(id="a", kind="section", row=0),
            FormElement(id="b", kind="section", row=1),
            FormElement(id="c", kind="section", row=2),
        ]
    )
    move_element(form, "c", row=0, column=0)
    assert [(e.id, e.row) for e in form.layout] == [("c", 0), ("a", 1), ("b", 2)]


def test_source_limit_is_explicit_in_every_affected_block(installed):
    from dbvisual.app.state import get_state
    from dbvisual.app.form_layout_service import load_result_blocks

    state = get_state()
    definition = state.store.get_definition(installed.definitions["sales_form"])
    form = FormSpec.from_json(definition["queryspec_json"])
    form.source_limit = 2
    results = load_result_blocks(form, {"start": "", "end": "", "area": ""}, state)
    assert results and all(
        r.truncated and r.loaded == 2 and r.revision.truncated for r in results
    )


def test_saved_sheet_row_formulas_are_available_to_result_blocks(installed):
    from dbvisual.app.form_service import FormElement
    from dbvisual.app.form_layout_service import load_result_blocks
    from dbvisual.app.state import get_state

    state = get_state()
    definition = state.store.get_definition(installed.definitions["sales_form"])
    form = FormSpec.from_json(definition["queryspec_json"])
    form.layout = [
        FormElement(
            id="row_total",
            kind="summary",
            field="row_margin_eur",
            source_definition_id=installed.definitions["sales_sheet"],
        )
    ]
    result = load_result_blocks(form, {}, state)[0]
    assert result.value == sum(row["row_margin_eur"] for row in result.rows)
    assert result.value > 0

    # A filter on the formula must see the same numbers as the unfiltered KPI.
    margins = [row["row_margin_eur"] for row in result.rows]
    bound = max(margins)
    form.layout.insert(0, FormElement(
        id="margin_min", kind="filter", field="row_margin_eur",
        filter_operator="ge", filter_type="number", targets=["row_total"],
    ))
    selected = load_result_blocks(form, {"margin_min": str(bound)}, state)[0]
    assert selected.value == sum(v for v in margins if v >= bound)
    assert len(selected.rows) == margins.count(bound)
    assert len(selected.all_rows) == len(margins)
