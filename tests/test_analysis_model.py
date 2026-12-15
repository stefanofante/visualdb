"""Saved analyses: versioned definitions, calculated columns and their checks.

Covers LA-06 (derived fields), LA-09 (label pins stored against the data key)
and LA-10 (an analysis is saved with its Sheet or Report and reopens).
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from dbvisual.app import state as app_state
from dbvisual.app.analysis.fields import (
    FormulaCycle,
    compute,
    evaluation_order,
    identifier_map,
    preview,
)
from dbvisual.app.analysis.model import (
    ANALYSIS_VERSION,
    AnalysisProblem,
    AnalysisSpec,
    Chart,
    FieldRef,
    FormulaField,
    LabelPin,
    Labels,
    Sensitivity,
    Series,
    check_analyses,
)
from dbvisual.app.definitions import DefinitionError, validated_json
from dbvisual.app.formula import FormulaError, evaluate, names_used
from dbvisual.app.report_service import ReportSpec
from dbvisual.app.rest_api import issue_token, router
from dbvisual.app.sheet_service import SheetSpec


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setattr(app_state, "_state", None)
    return app_state.init_state(
        tmp_path / "metadata.db", use_keyring=False, data_dir=tmp_path
    )


def _sheet(cid: int, **extra) -> dict:
    columns = [{"table": "orders", "name": n} for n in ("id", "qty", "price")]
    return {
        "connection_id": cid,
        "spec": {"main_table": "orders", "columns": columns},
        **extra,
    }


def _analysis(name: str = "Totals", **extra) -> AnalysisSpec:
    total = FormulaField(
        id="f_total", name="total", expression="qty * price", unit="EUR"
    )
    return AnalysisSpec(
        id=extra.pop("id", "an_1"),
        name=name,
        formulas=[total],
        chart=Chart(
            type="column",
            x=FieldRef.source("id"),
            series=[
                Series(
                    id="s_1",
                    y=FieldRef.formula("f_total"),
                    labels=Labels(mode="pinned", pins=[LabelPin(id="p_1", key="[7]")]),
                )
            ],
        ),
        **extra,
    )


# -- evaluator: missing values and errors -------------------------------------


def test_missing_inputs_propagate_and_errors_are_explained() -> None:
    row = {"a": 6, "b": None, "zero": 0, "text": "abc"}
    assert evaluate("a * 2", row, missing=True) == 12
    assert evaluate("a + b", row, missing=True) is None
    assert evaluate("-b", row, missing=True) is None
    assert evaluate("sqrt(b)", row, missing=True) is None
    assert evaluate("a > b", row, missing=True) is None
    # A function that handles the missing value decides the result.
    assert evaluate("coalesce(b, 0) + a", row, missing=True) == 6
    assert evaluate("1 if is_missing(b) else 2", row, missing=True) == 1
    with pytest.raises(FormulaError, match="Division by zero"):
        evaluate("a / zero", row, missing=True)
    with pytest.raises(FormulaError, match="outside its domain"):
        evaluate("log10(zero)", row, missing=True)
    with pytest.raises(FormulaError):
        evaluate("a + text", row, missing=True)
    # The original strict mode of sheet formulas is unchanged.
    with pytest.raises(FormulaError):
        evaluate("a + b", row)
    assert evaluate("10 ** (a / 20)", row) == pytest.approx(1.9952623149688795)
    assert names_used("round(qty * price, 2) + coalesce(extra, 0)") == {
        "qty",
        "price",
        "extra",
    }


def test_bounded_evaluation_still_applies() -> None:
    for expression in (
        "9 ** 9 ** 9",
        "'a' * 10 ** 9",
        "x.__class__",
        "__import__('os')",
    ):
        with pytest.raises(FormulaError):
            evaluate(expression, {"x": 1}, missing=True)


# -- calculated columns -------------------------------------------------------


def test_fields_resolve_by_identifier_not_by_label() -> None:
    mapping = identifier_map(
        ["qty", "unit price", "unit_price", "sum", "class", "2024"]
    )
    assert mapping == {
        "qty": "qty",
        "unit_price": "unit_price",  # the real field keeps its own name
        "unit_price_2": "unit price",
        "sum_field": "sum",  # a function name cannot be used as a field
        "f_class": "class",
        "f_2024": "2024",
    }


def test_formulas_depend_on_each_other_in_any_listing_order() -> None:
    formulas = [
        FormulaField(name="share", expression="total / grand"),
        FormulaField(name="total", expression="qty * unit_price"),
    ]
    rows = [
        {"qty": 2, "unit price": 5, "grand": 40},
        {"qty": None, "unit price": 3, "grand": 40},
        {"qty": 1, "unit price": 4, "grand": 0},
    ]
    fields = ["qty", "unit price", "grand"]
    assert [f.name for f in evaluation_order(formulas, fields)] == ["total", "share"]
    computed = compute(rows, formulas, fields)
    assert [r["total"] for r in computed.rows] == [10, None, 4]
    assert [r["share"] for r in computed.rows] == [0.25, None, None]
    # Row 2 is missing (an input was empty); row 3 is invalid, with its reason.
    assert computed.invalid == {"share": {2: "Division by zero."}}
    assert computed.invalid_count("total") == 0
    assert "total" not in rows[0]  # the source rows are not modified


def test_cycles_and_unknown_names_are_rejected() -> None:
    loop = [
        FormulaField(name="a", expression="b + 1"),
        FormulaField(name="b", expression="c * 2"),
        FormulaField(name="c", expression="a - 1"),
    ]
    with pytest.raises(FormulaCycle, match="a -> b -> c -> a"):
        evaluation_order(loop, [])
    with pytest.raises(FormulaCycle, match="unknown field.*ghost"):
        evaluation_order([FormulaField(name="x", expression="ghost + 1")], ["qty"])
    with pytest.raises(FormulaCycle, match="Invalid syntax"):
        evaluation_order([FormulaField(name="x", expression="qty +")], ["qty"])
    # A broken definition fills its column with missing values, with the reason.
    computed = compute([{"qty": 1}], loop, ["qty"])
    assert computed.rows == [{"qty": 1, "a": None, "b": None, "c": None}]
    assert set(computed.broken) == {"a", "b", "c"}


def test_preview_explains_the_first_failing_row() -> None:
    rows = [{"qty": 4, "d": 2}, {"qty": 4, "d": 0}]
    assert preview("qty / d", rows, [], ["qty", "d"]) == (
        [2.0, None],
        "Row 2: Division by zero.",
    )
    assert preview("qty * 2", rows, [], ["qty", "d"]) == ([8, 8], None)
    assert preview("", rows, [], ["qty", "d"])[1] == "Enter an expression."
    assert "unknown field" in preview("nope + 1", rows, [], ["qty", "d"])[1]


# -- persistence --------------------------------------------------------------


def test_definitions_saved_before_analyses_existed_still_load() -> None:
    old_sheet = '{"connection_id": 3, "spec": {"main_table": "orders"}, "rls": false}'
    old_report = '{"connection_id": 3, "source": "custom", "custom_sql": "select 1"}'
    assert SheetSpec.from_json(old_sheet).analyses == []
    assert ReportSpec.from_json(old_report).analyses == []


def test_analysis_round_trips_through_the_definition(service) -> None:
    cid = service.store.create_connection("c", "sqlite")
    analysis = _analysis(
        sensitivity=Sensitivity(
            formula_id="f_total", input=FieldRef.source("price"), lower=1, upper=9
        ),
        search="pen",
        column_filters={
            "qty": {"filterType": "number", "type": "greaterThan", "filter": 1}
        },
        sort=[{"colId": "id", "sort": "desc"}],
        selected_keys=["[7]"],
    )
    stored = validated_json(
        "sheet", _sheet(cid, analyses=[analysis.model_dump(mode="json")]), service.store
    )
    reopened = SheetSpec.from_json(stored).analyses[0]
    assert reopened == analysis
    assert reopened.version == ANALYSIS_VERSION and reopened.editable
    # Ids are stable: the series still points at the formula, the pin at its key.
    assert reopened.chart.series[0].y == FieldRef.formula("f_total")
    assert reopened.chart.series[0].labels.pins[0].key == "[7]"
    # Nothing but settings is stored.
    assert "rows" not in stored and "password" not in stored


def test_unusable_analyses_are_refused_with_the_reason(service) -> None:
    cid = service.store.create_connection("c", "sqlite")

    def refused(match: str, analysis: dict | AnalysisSpec, *more) -> None:
        payload = [
            a.model_dump(mode="json") if isinstance(a, AnalysisSpec) else a
            for a in (analysis, *more)
        ]
        with pytest.raises(DefinitionError, match=match):
            validated_json("sheet", _sheet(cid, analyses=payload), service.store)

    refused("share the id", _analysis(), _analysis(name="Other"))
    refused("are named", _analysis(), _analysis(id="an_2"))
    shadow = _analysis()
    shadow.formulas[0].name = "qty"
    refused("cannot reuse the name of a query field", shadow)
    cyclic = _analysis()
    cyclic.formulas.append(FormulaField(name="again", expression="total + again"))
    refused("depend on each other", cyclic)
    dangling = _analysis()
    dangling.chart.x = FieldRef.source("missing_column")
    refused("X axis refers to the unknown field", dangling)
    refused(
        "lower bound",
        {
            "name": "S",
            "sensitivity": {
                "formula_id": "f",
                "input": {"ref": "qty"},
                "lower": 5,
                "upper": 1,
            },
        },
    )
    refused(
        "fractions between 0 and 1", {"name": "P", "statistics": {"percentiles": [95]}}
    )


def test_analysis_from_a_newer_release_is_kept_but_not_edited() -> None:
    future = {
        "id": "an_future",
        "version": ANALYSIS_VERSION + 1,
        "name": "From the future",
        "hologram": {"depth": 3},  # a setting this release does not know
    }
    sheet = SheetSpec.model_validate(
        {"connection_id": 1, "spec": {"main_table": "t"}, "analyses": [future]}
    )
    kept = sheet.analyses[0]
    assert not kept.editable
    check_analyses(sheet.analyses, ["id"])  # only its id is checked
    # Saving the definition again writes the unknown settings back unchanged.
    again = json.loads(sheet.to_json())["analyses"][0]
    assert (
        again["hologram"] == {"depth": 3} and again["version"] == ANALYSIS_VERSION + 1
    )
    with pytest.raises(AnalysisProblem, match="share the id"):
        check_analyses([kept, kept], ["id"])


def test_custom_sql_report_accepts_fields_known_only_at_run_time(service) -> None:
    cid = service.store.create_connection("c", "sqlite")
    report = {
        "connection_id": cid,
        "source": "custom",
        "custom_sql": "SELECT region, sum(amount) AS total FROM sales GROUP BY region",
        "analyses": [
            {
                "name": "By region",
                "formulas": [{"name": "share", "expression": "total / 100"}],
                "chart": {
                    "type": "pie",
                    "x": {"ref": "region"},
                    "series": [{"y": {"ref": "total"}}],
                },
            }
        ],
    }
    stored = ReportSpec.from_json(validated_json("report", report, service.store))
    assert stored.analyses[0].chart.type == "pie"
    report["analyses"][0]["formulas"].append({"name": "loop", "expression": "loop + 1"})
    with pytest.raises(DefinitionError, match="depend on each other"):
        validated_json("report", report, service.store)


@pytest.mark.anyio
async def test_rest_round_trip_keeps_analyses_and_uses_etags(service) -> None:
    store = service.store
    app_id = store.create_application("Sales")
    cid = store.create_connection("Source", "sqlite")
    api = FastAPI()
    api.include_router(router)
    headers = {"Authorization": f"Bearer {issue_token(app_id)}"}
    path = f"/api/v1/apps/{app_id}/definitions"
    body = {
        "kind": "sheet",
        "name": "Orders",
        "specification": _sheet(cid, analyses=[_analysis().model_dump(mode="json")]),
    }
    async with AsyncClient(
        transport=ASGITransport(app=api), base_url="http://test"
    ) as client:
        created = await client.post(path, headers=headers, json=body)
        assert created.status_code == 201
        uri, etag = created.headers["location"], created.headers["etag"]
        exported = (await client.get(uri, headers=headers)).json()
        assert (
            exported["specification"]["analyses"][0]["formulas"][0]["id"] == "f_total"
        )

        # Import the export into a second definition: same analysis, same ids.
        copy = {
            **body,
            "name": "Orders copy",
            "specification": exported["specification"],
        }
        assert (await client.post(path, headers=headers, json=copy)).status_code == 201

        # Two editors change the same definition: the second write is refused.
        renamed = json.loads(json.dumps(exported["specification"]))
        renamed["analyses"][0]["name"] = "Renamed"
        first = await client.put(
            uri,
            headers={**headers, "If-Match": etag},
            json={**body, "specification": renamed},
        )
        assert first.status_code == 200
        stale = await client.put(
            uri,
            headers={**headers, "If-Match": etag},
            json={**body, "specification": exported["specification"]},
        )
        assert stale.status_code == 412
        broken = json.loads(json.dumps(renamed))
        broken["analyses"][0]["chart"]["x"] = {"ref": "ghost"}
        refused = await client.put(
            uri,
            headers={**headers, "If-Match": first.headers["etag"]},
            json={**body, "specification": broken},
        )
        assert refused.status_code == 422 and "ghost" in refused.json()["detail"]
