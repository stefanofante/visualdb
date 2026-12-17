from decimal import Decimal

import pytest

from dbvisual.app.workbook_formulas import Blocked, Calculation, Error
from dbvisual.core.comparison import compare
from dbvisual.core.excel import Cell, Sheet, Workbook


def calc():
    source = Sheet(
        "Unseen 42",
        cells={"A1": Cell(2), "A2": Cell(5), "B1": Cell("pear"), "C1": Cell(6)},
    )
    out = Sheet(
        "Answer",
        cells={
            "A" + str(i): Cell(999, "=" + f)
            for i, f in enumerate(
                [
                    "SUM(Units)",
                    "ROUND('Unseen 42'!$A1*1.225,2)",
                    "IF(A1=7,A2,0)",
                    "IFERROR(0/0,77)",
                    "COUNT(Units)+MIN(Units)+MAX(Units)+AVERAGE(Units)",
                    "VLOOKUP(\"pear\",'Unseen 42'!B1:C1,2,FALSE)",
                    "A8",
                    "A7",
                    "UNSAFE(3)",
                    "IFERROR(A9,9)",
                    "'missing'!B9",
                    "2/0",
                    "XLOOKUP(2,'Unseen 42'!A1:A2,'Unseen 42'!C1:C2)",
                    "[bad]x!A2",
                ],
                1,
            )
        },
    )
    return Workbook(
        "a",
        1900,
        {x.name: x for x in [source, out]},
        names={"Units": "'Unseen 42'!$A$1:$A$2"},
    )


def test_formula_graph():
    c = Calculation(calc())
    assert [c.get("Answer!A" + str(i)) for i in range(1, 7)] == [
        7,
        Decimal("2.45"),
        Decimal("2.45"),
        77,
        Decimal("12.5"),
        6,
    ]
    for i in (7, 8, 9, 10, 11, 14):
        assert isinstance(c.get("Answer!A" + str(i)), Blocked)
    assert c.get("Answer!A12") == Error("#DIV/0!")
    assert c.get("Answer!A13") == 6
    items = list(
        c.matrix(
            {"Answer!A1": 999, "Answer!A9": 999, "Answer!A12": {"error": "#DIV/0!"}}
        )
    )
    assert [items[i]["status"] for i in (0, 1, 6, 8, 11)] == [
        "different",
        "missing-reference",
        "unresolved",
        "unresolved",
        "match",
    ]
    changed = Calculation(calc(), {"Unseen 42!A1": 4})
    assert changed.revision != c.revision
    assert changed.get("Answer!A1") == 9
    with pytest.raises(ValueError):
        Calculation(calc(), {"Answer!A1": 999})


def test_tolerance():
    assert compare(100, 101, 0, 0.01).status == "match"
    assert compare(100, 101.00001, 0, 0.01).status == "different"
    assert compare(0, 0.1, 0, 500).status == "different"
    assert compare("1", 1).status == "type"
    assert compare(False, 0).status == "type"
    assert compare(1, float("nan")).status == "non-finite"
    for t in (float("inf"), -1):
        with pytest.raises(ValueError):
            compare(0, 0, t)
