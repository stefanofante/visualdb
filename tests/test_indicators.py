import json
from decimal import Decimal
import pytest
from pydantic import ValidationError
from dbvisual.app.indicators import Indicator, export_snapshot, measure
from dbvisual.app.form_service import FormElement
from dbvisual.app.form_layout_service import BlockResult


def element(**kwargs):
    return FormElement(
        id="metric", kind="summary", field="x", indicator=Indicator(**kwargs)
    )


def test_intervals_and_bounds_are_unambiguous():
    bands = [
        dict(name="low", lower=0, upper=10),
        dict(name="ok", lower=10, upper=20, include_upper=True),
    ]
    e = element(bands=bands)
    assert measure(e, [{"x": 10}]).band.name == "ok"
    assert measure(e, [{"x": 20}]).band.name == "ok"
    bands[0]["include_upper"] = True
    with pytest.raises(ValidationError):
        element(bands=bands)
    with pytest.raises(ValidationError):
        element(lower=1, upper=0)


@pytest.mark.parametrize(
    "ref,mode,expected,reason",
    [
        (10, "absolute", 20, ""),
        (-10, "absolute", 220, ""),
        (-10, "signed", -220, ""),
        (-10, "unavailable", None, "negative"),
        (0, "absolute", None, "zero"),
        (None, "absolute", None, "no_reference"),
    ],
)
def test_comparison(ref, mode, expected, reason):
    reading = measure(element(reference=ref, negative=mode), [{"x": 12}])
    assert reading.percent == expected
    assert reading.reason == reason


def test_trend_and_export_keep_scope_and_decimal_values():
    e = element(display="trend", period="day", previous=True)
    rows = [dict(x="0.2", day=2), dict(x="0.2", day=1), dict(x="0.1", day=2)]
    r = measure(e, rows)
    assert r.value == Decimal("0.3") and r.percent == 50
    assert len(r.current) == 2 and len(r.baseline) == 1
    assert measure(e, [dict(x=None, day=1)]).value is None
    assert measure(e, [dict(x=0, day=1)]).value == 0
    block = BlockResult(
        e,
        "sales",
        rows,
        ["x", "day"],
        3,
        True,
        value=r.value,
        reading=r,
        read_at="before",
    )
    saved = json.loads(export_snapshot([block], "now", True))
    assert saved["blocks"][0]["value"] == "0.3"
    assert saved["blocks"][0]["partial"] and saved["stale"]
    assert saved["blocks"][0]["read_at"] == "before"
    assert FormElement.model_validate_json(e.model_dump_json()) == e
