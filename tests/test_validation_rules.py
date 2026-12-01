"""Validation rules report a problem with the value or with the rule itself;
they never raise.
"""

from __future__ import annotations

from datetime import date, datetime


from dbvisual.app.validation import FieldRule, rule_problems, validate_field

# -- M03: rules report problems instead of raising ----------------------------


def test_date_rules_accept_datetime_values() -> None:
    rule = FieldRule(date_not_before="2026-01-10", date_not_after="2026-01-20")
    assert validate_field(rule, datetime(2026, 1, 15, 9, 30)) == []
    assert validate_field(rule, datetime(2026, 1, 5, 9, 30)) == [
        "Not before 2026-01-10."
    ]
    assert validate_field(rule, date(2026, 1, 25)) == ["Not after 2026-01-20."]
    assert validate_field(rule, "2026-01-15T09:30:00") == []


def test_number_rules_reject_nan_and_infinity() -> None:
    rule = FieldRule(min=0, max=10)
    for value in (float("nan"), "nan", float("inf"), "-Infinity"):
        assert validate_field(rule, value) == ["Must be a number."]
    assert validate_field(rule, "7.5") == []


def test_invalid_patterns_are_reported_not_raised() -> None:
    broken = FieldRule(regex="(", allowed_chars="a-", forbidden_chars="z-a")
    assert validate_field(broken, "abc")  # messages, no exception
    problems = rule_problems(broken)
    assert any("regex" in p for p in problems)
    assert any("forbidden_chars" in p for p in problems)
    assert rule_problems(FieldRule(date_not_before="soon")) == [
        "date_not_before must be an ISO date or 'today'."
    ]
    assert rule_problems(FieldRule(min=5, max=1)) == ["min is greater than max."]
    assert rule_problems(FieldRule(regex="[A-Z]+", date_not_after="today")) == []
