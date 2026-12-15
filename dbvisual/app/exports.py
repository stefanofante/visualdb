"""CSV text for two different readers: other programs and spreadsheet users.

* :func:`data_csv` writes values exactly as stored. Use it for data exchange and
  for files that will be imported again.
* :func:`spreadsheet_csv` is for files a person opens in Excel, LibreOffice or
  Google Sheets. Those programs run a text cell that starts with ``=``, ``+``,
  ``-`` or ``@`` as a formula, which lets data typed by a third party execute on
  the reader's machine (CSV injection). Such text cells get a leading apostrophe,
  the convention spreadsheets display as literal text. Numbers, dates and
  booleans are typed values and are written unchanged.

The apostrophe changes the exported text, so a spreadsheet CSV is not a
loss-free copy of the table.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Sequence
from typing import Any

# A tab or carriage return ahead of the trigger character is skipped by the
# spreadsheet's parser, so those lead-ins are neutralised as well.
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


def neutralize_formula(value: Any) -> Any:
    """Prefix an apostrophe to text a spreadsheet would evaluate as a formula."""
    if isinstance(value, str) and value.startswith(_FORMULA_LEAD):
        return "'" + value
    return value


def data_csv(header: Sequence[str], records: Iterable[Sequence[Any]]) -> str:
    """Render ``records`` (sequences aligned with ``header``) unchanged."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(header)
    writer.writerows(records)
    return buffer.getvalue()


def spreadsheet_csv(
    header: Sequence[str], fields: Sequence[str], rows: Iterable[dict[str, Any]]
) -> str:
    """Render ``rows`` (dicts keyed by ``fields``) for opening in a spreadsheet."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow([neutralize_formula(name) for name in header])
    for row in rows:
        writer.writerow([neutralize_formula(row.get(field)) for field in fields])
    return buffer.getvalue()
