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


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ('SUM(TRUE,2,"3")', 6),
        ("AVERAGE(FALSE,4)", 2),
        ('COUNT(TRUE,"3",FALSE,"x")', 3),
        ("SUM(B1:B3)", 7),
        ("COUNT(B1:B3)", 1),
        ('SUM(B1,B2,"4")', 4),
        ('SUM("not a number")', Error("#VALUE!")),
        ("IFERROR(0^-1,9)", 9),
        ("IFERROR(0^0,99)", 99),
        ("C1=0", True),
        ('C1=""', True),
        ('1<"0"', True),
        ("IF(C1,1,2)", 2),
        ('IFERROR("a"+1,12)', 12),
        ("IFERROR(1/0,77)", 77),
        ('1="1"', False),
        ("0=FALSE", False),
    ],
)
def test_direct_arguments_and_sheet_references(expression, expected):
    sheet = Sheet("Samples", cells={
        "A1": Cell(123, "=" + expression),
        "B1": Cell(True), "B2": Cell("3"), "B3": Cell(7),
    })
    result = Calculation(Workbook("check", 1900, {"Samples": sheet})).get("Samples!A1")
    assert result == expected
    if isinstance(expected, bool):
        assert result is expected


@pytest.mark.parametrize("calendar,serial", [(1900, 46023), (1904, 44561)])
def test_date_system_controls_formula_values_and_date_inputs(calendar, serial):
    import datetime as dt

    sheet = Sheet("Dates", cells={
        "A1": Cell(dt.datetime(2026, 1, 1)),
        "B1": Cell(None, "=DATE(2026,1,1)"),
        "C1": Cell(None, "=B1-A1"),
        "D1": Cell(None, "=DATE(2025,13,1)"),
    })
    result = Calculation(Workbook("dates", calendar, {"Dates": sheet}))
    assert result.get("Dates!B1") == result.get("Dates!D1") == serial
    assert result.get("Dates!C1") == 0
    assert result.stored_value("Dates!B1", "timestamp") == dt.datetime(2026, 1, 1)
    assert result.stored_value("Dates!D1", "date") == dt.date(2026, 1, 1)


def test_cross_sheet_cycles_stay_unresolved():
    a = Sheet("Data", cells={"A1": Cell(1, "=Summary!B1")})
    b = Sheet("Summary", cells={"B1": Cell(1, "=Data!A1"), "C1": Cell(0, "=IFERROR(B1,0)")})
    calc = Calculation(Workbook("cycle", 1900, {"Data": a, "Summary": b}))
    assert all(isinstance(calc.get(k), Blocked) for k in calc.formulas)


def test_qualified_local_name_uses_the_defining_hidden_sheet():
    inputs = Sheet("Parts", cells={
        "A1": Cell(3), "B1": Cell(999, "='Hidden rates'!Price*A1"),
        "C1": Cell(999, "=Price*A1"), "D1": Cell(0, "='Missing'!Price"),
    })
    rates = Sheet("Hidden rates", hidden=True, cells={"A1": Cell(12)})
    book = Workbook("rates", 1900, {s.name: s for s in (inputs, rates)}, names={
        "Hidden rates!Price": "UnitCost", "Hidden rates!UnitCost": "$A$1",
        "Parts!Price": "Parts!A1", "Price": "Parts!A1",
    })
    calc = Calculation(book)
    assert calc.get("Parts!B1") == 36 and calc.get("Parts!C1") == 9
    assert calc.dependencies["Parts!B1"] == {"Parts!A1", "Hidden rates!A1"}
    assert isinstance(calc.get("Parts!D1"), Blocked)
    assert Calculation(book, {"Hidden rates!A1": 8}).get("Parts!B1") == 24


@pytest.mark.parametrize("reverse", [False, True])
def test_deep_forward_chain_across_hidden_sheet_is_independent_of_sheet_order(reverse):
    end = 2500
    summary = Sheet("Totals", cells={
        "A1": Cell(-1, "='Step costs'!A1+1"),
        "B1": Cell(-1, "='Step costs'!B1"),
        "B2": Cell(-1, "=B1+A1"),
    })
    steps = Sheet("Step costs", hidden=True, cells={
        f"A{i}": Cell(-1, f"=A{i + 1}+1") for i in range(1, end)
    })
    steps.cells[f"A{end}"] = Cell(1)
    steps.cells["B1"] = Cell(-1, "=Totals!B1")
    order = [steps, summary] if reverse else [summary, steps]
    book = Workbook("chain", 1900, {sheet.name: sheet for sheet in order})
    for start in (1, 7):
        result = Calculation(book, {f"Step costs!A{end}": start})
        assert result.get("Totals!A1") == start + end
        for address in ("Step costs!B1", "Totals!B1", "Totals!B2"):
            assert isinstance(result.get(address), Blocked)
