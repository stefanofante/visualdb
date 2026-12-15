"""How the values of a CSV file are written: the options of import and export.

DBVisual itself shows and accepts numbers, dates and times in one fixed form,
whatever the regional settings of the computer: a point as decimal separator,
``2026-12-31`` for a date, ``13:30:00`` for a time. A CSV file is the place
where another convention arrives or is expected, so the options live here and
apply to one import or one export:

``delimiter``  between fields: comma, semicolon or tab
``decimal``    decimal separator of numbers: point or comma
``date``       order of a date: ``iso`` 2026-12-31, ``dmy`` 31/12/2026,
               ``mdy`` 12/31/2026
``time``       ``24`` 13:30 or ``12`` 1:30 PM

The defaults (:data:`DEFAULT`) are the application's own form.

Typing a column
    A column gets a type only when *every* non-empty value of it can be read
    as that type under the chosen options, so loading the file cannot fail on
    a value halfway. A code such as ``00123`` or ``+5`` is not a number: it
    would not come back as written, so its column stays text. Thousands
    separators are not accepted, for the same reason and because ``1.234``
    would be ambiguous. A date such as ``03/04/2026`` has no meaning of its
    own: it is read in the order the user chose, and only in that order.

The same functions convert the values when the file is loaded, so what the
analysis judged (the type, and whether the values of a column are distinct) is
exactly what is written to the database.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import re
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

DELIMITERS = {
    ",": tr("ui.65011f852eda"),
    ";": tr("ui.d5c917221a58"),
    "\t": tr("ui.fe06eb6459c8"),
}
DECIMALS = {".": tr("ui.f3f5d22c7e9f"), ",": tr("ui.c25862e71676")}
DATES = {
    "iso": tr("ui.a5e632c8ec09"),
    "dmy": tr("ui.af8ee5e5dcbe"),
    "mdy": tr("ui.89f9d9d8b528"),
}
TIMES = {"24": tr("ui.6e35b2f23e46"), "12": tr("ui.4dc75187e70f")}

#: Column types an import can propose, most specific first.
TYPES = ("integer", "decimal", "date", "timestamp", "time", "text")
TYPE_LABELS = {
    "integer": tr("csv_format.2d2c54082e1a"),
    "decimal": tr("csv_format.5b7088c3751c"),
    "date": tr("form_layout.date_eb9a4b"),
    "timestamp": tr("csv_format.07c9c3a5e0d9"),
    "time": tr("csv_format.6c82e6dd8680"),
    "text": tr("form_layout.text_c3328c"),
}


@dataclass(frozen=True)
class CsvFormat:
    """The conventions of one CSV file."""

    delimiter: str = ","
    decimal: str = "."
    date: str = "iso"
    time: str = "24"

    def __post_init__(self) -> None:
        if self.delimiter not in DELIMITERS:
            raise ValueError(tr("csv_format.the_delimiter_must_be_a_comma_a_d5e12b"))
        if self.decimal not in DECIMALS:
            raise ValueError(
                tr("csv_format.the_decimal_separator_must_be_a_point_ab486a")
            )
        if self.date not in DATES or self.time not in TIMES:
            raise ValueError(tr("csv_format.unknown_date_or_time_format_a38277"))
        if self.delimiter == self.decimal:
            raise ValueError(
                tr("csv_format.the_decimal_separator_and_the_column_delimiter_2868fe")
            )


DEFAULT = CsvFormat()

_INTEGER = re.compile(r"^-?(0|[1-9]\d*)$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_SLASH_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
_TIME_24 = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?$")
_TIME_12 = re.compile(
    r"^(\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?\s*([AaPp])\.?[Mm]\.?$"
)


def parse_integer(text: str) -> int | None:
    """A 32-bit integer written canonically (no ``+``, no leading zeros)."""
    text = text.strip()
    if not _INTEGER.match(text):
        return None
    number = int(text)
    return number if -(2**31) <= number < 2**31 else None


_DECIMAL = {
    mark: re.compile(
        rf"^\s*(-?(?:0|[1-9]\d*))(?:{re.escape(mark)}(\d+))?([eE][+-]?\d+)?\s*$"
    )
    for mark in DECIMALS
}


def decimal_parts(text: str, fmt: CsvFormat) -> tuple[str, str] | None:
    """``(whole, fraction)`` of a number written with the format's separator.

    The cheap test the analysis runs on every value: no ``Decimal`` is built.
    The whole part is canonical (no ``+``, no leading zeros, no grouping) and
    a separator is followed by at least one digit.
    """
    match = _DECIMAL[fmt.decimal].match(text)
    if match is None:
        return None
    if match.group(3):
        # Expand exported scientific notation without rounding via Decimal context.
        exponent = int(match.group(3)[1:])
        if abs(exponent) > 1000:
            return None
        value = Decimal(text.strip().replace(fmt.decimal, "."))
        whole, _, fraction = format(value, "f").partition(".")
        return whole, fraction
    return match.group(1), match.group(2) or ""


def parse_decimal(text: str, fmt: CsvFormat) -> Decimal | None:
    """A number with the format's decimal separator, digits kept as written.

    ``12,50`` (comma format) is ``Decimal("12.50")``: the trailing zero stays.
    Whole numbers are accepted too, so a column may mix ``3`` and ``2,5``.
    """
    parts = decimal_parts(text, fmt)
    if parts is None:
        return None
    whole, fraction = parts
    return Decimal(f"{whole}.{fraction}" if fraction else whole)


def parse_date(text: str, fmt: CsvFormat) -> date | None:
    """A date in the order of the format; ``None`` when it is not one."""
    text = text.strip()
    if fmt.date == "iso":
        match = _ISO_DATE.match(text)
        parts = match.groups() if match else None
        order = (0, 1, 2)
    else:
        match = _SLASH_DATE.match(text)
        parts = match.groups() if match else None
        order = (2, 1, 0) if fmt.date == "dmy" else (2, 0, 1)
    if parts is None:
        return None
    try:
        return date(int(parts[order[0]]), int(parts[order[1]]), int(parts[order[2]]))
    except ValueError:  # 31/02/2026, or a month above 12 in the chosen order
        return None


def parse_time(text: str, fmt: CsvFormat) -> time | None:
    """A time of day in the format's 24-hour or 12-hour notation."""
    text = text.strip()
    try:
        if fmt.time == "24":
            match = _TIME_24.match(text)
            if not match:
                return None
            hour, minute, second, fraction = match.groups()
            micro = int((fraction or "0").ljust(6, "0"))
            return time(int(hour), int(minute), int(second or 0), micro)
        match = _TIME_12.match(text)
        if not match:
            return None
        hour, minute, second, fraction, half = match.groups()
        hour_number = int(hour)
        if not 1 <= hour_number <= 12:
            return None
        hour_number = hour_number % 12 + (12 if half in "Pp" else 0)
        return time(
            hour_number,
            int(minute),
            int(second or 0),
            int((fraction or "0").ljust(6, "0")),
        )
    except ValueError:
        return None


def parse_timestamp(text: str, fmt: CsvFormat) -> datetime | None:
    """A date and a time separated by a space or ``T``."""
    text = text.strip()
    head, separator, tail = text.replace("T", " ", 1).partition(" ")
    if not separator:
        return None
    day, clock = parse_date(head, fmt), parse_time(tail.strip(), fmt)
    if day is None or clock is None:
        return None
    return datetime.combine(day, clock)


def parser(kind: str, fmt: CsvFormat):
    """The function that reads one value of a column of type ``kind``."""
    if kind == "integer":
        return parse_integer
    if kind == "decimal":
        return lambda text: parse_decimal(text, fmt)
    if kind == "date":
        return lambda text: parse_date(text, fmt)
    if kind == "timestamp":
        return lambda text: parse_timestamp(text, fmt)
    if kind == "time":
        return lambda text: parse_time(text, fmt)
    return lambda text: text  # text is stored as written


def converter(kind: str, fmt: CsvFormat):
    """The function that turns the text of a column into the value stored.

    Made once per column and called for every row. Empty text is ``NULL``;
    text that cannot be read raises ``ValueError`` naming the value.
    """
    if kind == "text":
        return lambda text: text if text != "" else None
    read = parser(kind, fmt)
    label = TYPE_LABELS[kind].lower()

    def to_value(text: str) -> Any:
        if text == "":
            return None
        value = read(text)
        if value is None:
            raise ValueError(
                tr("csv_format.text_r_is_not_a_label_57585c", text=text, label=label)
            )
        return value

    return to_value


def convert(text: str, kind: str, fmt: CsvFormat) -> Any:
    """The value written to the database for ``text``; empty text is ``NULL``."""
    return converter(kind, fmt)(text)


def candidate_types(text: str, fmt: CsvFormat) -> set[str]:
    """Every type the single value ``text`` can be read as (besides text)."""
    found = set()
    if parse_integer(text) is not None:
        found.add("integer")
    if parse_decimal(text, fmt) is not None:
        found.add("decimal")
    if parse_date(text, fmt) is not None:
        found.add("date")
    if parse_timestamp(text, fmt) is not None:
        found.add("timestamp")
    if parse_time(text, fmt) is not None:
        found.add("time")
    return found


def app_text(value: Any) -> str:
    """``value`` in the application's own form, as the preview shows it."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, (date, time)):
        return value.isoformat()
    return str(value)


def format_value(value: Any, fmt: CsvFormat) -> Any:
    """``value`` as it is written to a CSV file in the format ``fmt``.

    With :data:`DEFAULT` every value is returned unchanged, so an export in
    the application's own form is what it always was.
    """
    if fmt == DEFAULT or value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.replace(".", fmt.decimal) if fmt.decimal != "." else text
    if isinstance(value, float):
        text = repr(value)
        if fmt.decimal != "." and "n" not in text:
            return text.replace(".", fmt.decimal)
        return text
    if isinstance(value, datetime):
        return f"{_format_date(value.date(), fmt)} {_format_time(value.time(), fmt)}"
    if isinstance(value, date):
        return _format_date(value, fmt)
    if isinstance(value, time):
        return _format_time(value, fmt)
    return value


def _format_date(value: date, fmt: CsvFormat) -> str:
    if fmt.date == "dmy":
        return f"{value.day:02d}/{value.month:02d}/{value.year:04d}"
    if fmt.date == "mdy":
        return f"{value.month:02d}/{value.day:02d}/{value.year:04d}"
    return value.isoformat()


def _format_time(value: time, fmt: CsvFormat) -> str:
    if fmt.time == "12":
        hour = value.hour % 12 or 12
        half = "PM" if value.hour >= 12 else "AM"
        fraction = f".{value.microsecond:06d}" if value.microsecond else ""
        return f"{hour}:{value.minute:02d}:{value.second:02d}{fraction} {half}"
    return value.isoformat(timespec="microseconds" if value.microsecond else "seconds")


def suggest_format(text: str) -> CsvFormat:
    """The format a file seems to use, judged from its header line.

    Only the delimiter is guessed: the one that splits the first line into most
    fields, a comma when in doubt. A semicolon-delimited file is offered the
    decimal comma that usually comes with it. Dates are never guessed.
    """
    first = text.split("\n", 1)[0]
    counts = {mark: _fields_outside_quotes(first, mark) for mark in DELIMITERS}
    best = max(counts, key=lambda mark: (counts[mark], mark == ","))
    if counts[best] <= 1:
        return DEFAULT
    return CsvFormat(delimiter=best, decimal="," if best == ";" else ".")


def _fields_outside_quotes(line: str, mark: str) -> int:
    quoted, count = False, 1
    for char in line:
        if char == '"':
            quoted = not quoted
        elif char == mark and not quoted:
            count += 1
    return count
