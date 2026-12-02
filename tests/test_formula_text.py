"""Formula conversion preserves identifiers and noncanonical numeric text."""

from decimal import Decimal

import pytest

from dbvisual.app.formula import _num, evaluate


@pytest.mark.parametrize("value", ["007", "00123", "1e3", "nan", "Infinity", "+12", " 12 "])
def test_noncanonical_numeric_strings_remain_text(value):
    assert _num(value) == value


@pytest.mark.parametrize("value,expected", [("12", 12.0), ("-3", -3.0), ("12.5", 12.5)])
def test_canonical_numeric_strings_become_numbers(value, expected):
    assert _num(value) == expected


def test_text_codes_work_in_submit_rules_and_decimals_remain_float():
    assert evaluate("zip == '00123'", {"zip": "00123"}) is True
    assert _num(Decimal("0.1")) == 0.1
