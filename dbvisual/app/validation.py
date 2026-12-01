"""Field-validation engine shared by form fields and sheet cells.

Pure and UI-agnostic: given a :class:`FieldRule` and a value it returns a list of
human-readable error messages (empty when valid).

Rules are authored by whoever builds the definition, so a rule can itself be
wrong (an invalid regular expression, an unparsable date bound). Validation never
raises for that: :func:`rule_problems` reports it when a definition is saved, and
:func:`validate_field` turns it into an ordinary error message at run time.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from dbvisual.app.numeric import Number, to_number

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^\+?[0-9 ()\-]{6,}$")
_ZIP_RE = re.compile(r"^[0-9A-Za-z \-]{3,10}$")
_URL_RE = re.compile(r"^https?://[^\s]+$")


class FieldRule(BaseModel):
    """Declarative validation rules for a single field/column."""

    required: bool = False
    min: float | None = None  # numeric minimum
    max: float | None = None  # numeric maximum
    min_len: int | None = None  # minimum string length
    max_len: int | None = None  # maximum string length
    allowed_chars: str | None = None  # regex character class, e.g. "A-Za-z0-9"
    forbidden_chars: str | None = None  # regex character class to reject
    regex: str | None = None  # full-match pattern
    fmt: str | None = None  # "email"|"phone"|"zip"|"url"|"credit_card"
    date_not_before: str | None = None  # ISO date or "today"
    date_not_after: str | None = None  # ISO date or "today"
    message: str | None = None  # overrides all default messages


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and value.strip() == "")


def _to_number(value: Any) -> Number | None:
    """Finite numbers only: ``NaN`` compares false to every bound and would pass."""
    return to_number(value)


def _to_date(value: Any) -> date | None:
    """Reduce a date, datetime or ISO text to a calendar date for comparison."""
    if isinstance(value, datetime):  # a datetime is also a date: check it first
        return value.date()
    if isinstance(value, date):
        return value
    if value == "today":
        return date.today()
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _luhn_ok(digits: str) -> bool:
    if not digits.isdigit() or len(digits) < 12:
        return False
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def _check_format(fmt: str, text: str) -> str | None:
    """Return an error message if ``text`` does not match ``fmt``, else ``None``."""
    if fmt == "email" and not _EMAIL_RE.match(text):
        return "Invalid email."
    if fmt == "phone" and not _PHONE_RE.match(text):
        return "Invalid phone number."
    if fmt == "zip" and not _ZIP_RE.match(text):
        return "Invalid ZIP/postal code."
    if fmt == "url" and not _URL_RE.match(text):
        return "Invalid URL."
    if fmt == "credit_card" and not _luhn_ok(re.sub(r"[ \-]", "", text)):
        return "Invalid credit card number."
    return None


_BAD_PATTERN = "This field has an invalid validation pattern."


def _pattern_ok(pattern: str, text: str, *, full: bool) -> bool | None:
    """Match ``text``; ``None`` means the rule's own pattern does not compile."""
    try:
        compiled = re.compile(pattern)
    except re.error:
        return None
    return bool(compiled.fullmatch(text) if full else compiled.search(text))


def rule_problems(rule: FieldRule) -> list[str]:
    """Return what is wrong with the rule itself (empty when it is usable)."""
    problems: list[str] = []
    for label, pattern in (
        ("regex", rule.regex),
        ("allowed_chars", f"[^{rule.allowed_chars}]" if rule.allowed_chars else None),
        (
            "forbidden_chars",
            f"[{rule.forbidden_chars}]" if rule.forbidden_chars else None,
        ),
    ):
        if pattern and _pattern_ok(pattern, "", full=False) is None:
            problems.append(f"{label} is not a valid pattern.")
    for label, bound in (
        ("date_not_before", rule.date_not_before),
        ("date_not_after", rule.date_not_after),
    ):
        if bound and _to_date(bound) is None:
            problems.append(f"{label} must be an ISO date or 'today'.")
    if rule.min is not None and rule.max is not None and rule.min > rule.max:
        problems.append("min is greater than max.")
    if rule.fmt and rule.fmt not in {"email", "phone", "zip", "url", "credit_card"}:
        problems.append(f"Unknown format {rule.fmt!r}.")
    return problems


def validate_field(rule: FieldRule, value: Any) -> list[str]:
    """Validate ``value`` against ``rule``; return a list of error messages.

    If ``rule.message`` is set and any check fails, it replaces the default
    messages with that single custom message.
    """
    errors: list[str] = []

    if _is_empty(value):
        if rule.required:
            errors.append("Required field.")
        return [rule.message] if (errors and rule.message) else errors

    text = str(value)

    if rule.min is not None or rule.max is not None:
        num = _to_number(value)
        if num is None:
            errors.append("Must be a number.")
        else:
            if rule.min is not None and num < rule.min:
                errors.append(f"Must be >= {rule.min:g}.")
            if rule.max is not None and num > rule.max:
                errors.append(f"Must be <= {rule.max:g}.")

    if rule.min_len is not None and len(text) < rule.min_len:
        errors.append(f"Minimum length {rule.min_len}.")
    if rule.max_len is not None and len(text) > rule.max_len:
        errors.append(f"Maximum length {rule.max_len}.")

    if rule.allowed_chars:
        found = _pattern_ok(f"[^{rule.allowed_chars}]", text, full=False)
        if found is None:
            errors.append(_BAD_PATTERN)
        elif found:
            errors.append("Contains characters that are not allowed.")
    if rule.forbidden_chars:
        found = _pattern_ok(f"[{rule.forbidden_chars}]", text, full=False)
        if found is None:
            errors.append(_BAD_PATTERN)
        elif found:
            errors.append("Contains forbidden characters.")

    if rule.regex:
        matched = _pattern_ok(rule.regex, text, full=True)
        if matched is None:
            errors.append(_BAD_PATTERN)
        elif not matched:
            errors.append("Invalid format.")

    if rule.fmt:
        msg = _check_format(rule.fmt, text)
        if msg:
            errors.append(msg)

    if rule.date_not_before or rule.date_not_after:
        dvalue = _to_date(value)
        if dvalue is None:
            errors.append("Invalid date.")
        else:
            lo = _to_date(rule.date_not_before) if rule.date_not_before else None
            hi = _to_date(rule.date_not_after) if rule.date_not_after else None
            if lo and dvalue < lo:
                errors.append(f"Not before {lo.isoformat()}.")
            if hi and dvalue > hi:
                errors.append(f"Not after {hi.isoformat()}.")

    return [rule.message] if (errors and rule.message) else errors
