"""Calculated columns of an analysis (requirement LA-06).

A calculated column is an expression over the fields of one row. It may use
query fields and other calculated columns; the graph of those uses must have no
cycle. Fields are referenced in expressions by an *identifier*: the field name
itself when it is a valid name, otherwise a derived one (``order_total`` for
``order total``). The identifier never depends on a display label.

Three outcomes are kept apart for every row:

* a value;
* **missing** - an input was empty, so the result is empty (``None``);
* **invalid** - the expression could not be computed (division by zero, a
  logarithm of zero, text where a number is needed). The value is ``None`` too,
  and the reason is recorded per field and row so the UI can explain it.

Calculated values are floating-point and exist only in the analysis: they are
never part of an insert or update.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import keyword
import re
from dataclasses import dataclass, field
from typing import Any

from dbvisual.app.analysis.model import FormulaField
from dbvisual.app.formula import FormulaError, evaluate, function_names, names_used


class FormulaCycle(ValueError):
    """Calculated columns refer to each other in a loop, or to an unknown name."""


def identifier_map(source_fields: list[str]) -> dict[str, str]:
    """Map the identifier used in expressions to each query field.

    A name that is a valid identifier maps to itself. Other names get letters,
    digits and underscores only; a suffix keeps two fields apart when they would
    collapse to the same identifier.
    """
    reserved = set(function_names()) | {"None", "null", "True", "False"}

    def usable(name: str) -> bool:
        return (
            name.isidentifier() and not keyword.iskeyword(name) and name not in reserved
        )

    # Fields that are already valid names keep them, whatever the listing order.
    mapping: dict[str, str] = {name: name for name in source_fields if usable(name)}
    for name in source_fields:
        if usable(name):
            continue
        candidate = re.sub(r"\W+", "_", name).strip("_") or "field"
        if candidate[0].isdigit() or keyword.iskeyword(candidate):
            candidate = f"f_{candidate}"
        if candidate in reserved:
            candidate = f"{candidate}_field"
        base, n = candidate, 1
        while candidate in mapping:
            n += 1
            candidate = f"{base}_{n}"
        mapping[candidate] = name
    return mapping


def evaluation_order(
    formulas: list[FormulaField], source_fields: list[str] | None
) -> list[FormulaField]:
    """Return ``formulas`` so that each comes after the ones it uses.

    Raises :class:`FormulaCycle` for a loop, an unknown name or an expression
    that cannot be parsed, naming the calculated column concerned. With
    ``source_fields=None`` (the fields of a custom SQL report are only known
    once it has run) unknown names are not checked.
    """
    known = set(identifier_map(source_fields)) if source_fields is not None else None
    by_name = {f.name: f for f in formulas}
    uses: dict[str, set[str]] = {}
    for formula in formulas:
        try:
            used = names_used(formula.expression)
        except FormulaError as exc:
            raise FormulaCycle(
                tr(
                    "fields.calculated_column_formula_name_r_exc_7982de",
                    formula_name=formula.name,
                    exc=exc,
                )
            ) from None
        unknown = [] if known is None else sorted(used - known - set(by_name))
        if unknown:
            raise FormulaCycle(
                tr(
                    "fields.calculated_column_formula_name_r_uses_unknown_a3a7b1",
                    formula_name=formula.name,
                    join_unknown=", ".join(unknown),
                )
            )
        uses[formula.name] = used & set(by_name)

    ordered: list[FormulaField] = []
    state: dict[str, int] = {}  # 1 = being visited, 2 = done

    def visit(name: str, path: list[str]) -> None:
        if state.get(name) == 2:
            return
        if state.get(name) == 1:
            loop = " -> ".join([*path[path.index(name) :], name])
            raise FormulaCycle(
                tr(
                    "fields.calculated_columns_depend_on_each_other_loop_cc77de",
                    loop=loop,
                )
            )
        state[name] = 1
        for dependency in sorted(uses[name]):
            visit(dependency, [*path, name])
        state[name] = 2
        ordered.append(by_name[name])

    for formula in formulas:
        visit(formula.name, [])
    return ordered


@dataclass
class Computed:
    """Rows extended with calculated columns, plus what could not be computed."""

    rows: list[dict[str, Any]]
    # field name -> {row index: reason}; only invalid results, not missing ones.
    invalid: dict[str, dict[int, str]] = field(default_factory=dict)
    # field name -> the reason the whole column failed (bad expression, cycle).
    broken: dict[str, str] = field(default_factory=dict)

    def invalid_count(self, name: str) -> int:
        return len(self.invalid.get(name, {}))


def compute(
    rows: list[dict[str, Any]],
    formulas: list[FormulaField],
    source_fields: list[str],
) -> Computed:
    """Return copies of ``rows`` with every calculated column added.

    The input rows are not modified. A column whose definition is unusable is
    filled with ``None`` and reported in ``broken`` rather than raising, so one
    bad formula does not take the whole analysis down.
    """
    if not formulas:
        return Computed(rows)
    result = Computed([dict(row) for row in rows])
    try:
        ordered = evaluation_order(formulas, source_fields)
    except FormulaCycle as exc:
        for formula in formulas:
            result.broken[formula.name] = str(exc)
            for row in result.rows:
                row[formula.name] = None
        return result
    identifiers = identifier_map(source_fields)
    aliases = {ident: name for ident, name in identifiers.items() if ident != name}
    for index, row in enumerate(result.rows):
        # Expressions see fields under their identifiers.
        scope = (
            row
            if not aliases
            else {**row, **{i: row.get(n) for i, n in aliases.items()}}
        )
        for formula in ordered:
            try:
                value = evaluate(formula.expression, scope, missing=True)
            except FormulaError as exc:
                value = None
                result.invalid.setdefault(formula.name, {})[index] = str(exc)
            if isinstance(value, bool):
                value = int(value)
            row[formula.name] = value
            if scope is not row:
                scope[formula.name] = value
    return result


def preview(
    expression: str,
    rows: list[dict[str, Any]],
    formulas: list[FormulaField],
    source_fields: list[str],
    *,
    name: str = "_preview",
    limit: int = 5,
) -> tuple[list[Any], str | None]:
    """Evaluate ``expression`` on the first rows for the formula editor.

    Returns ``(values, problem)``: ``problem`` is a message when the expression
    is unusable as a whole or failed on one of the previewed rows.
    """
    candidate = FormulaField(id="_preview", name=name, expression=expression or "0")
    others = [f for f in formulas if f.name != name]
    if not (expression or "").strip():
        return [], "Enter an expression."
    try:
        evaluation_order([*others, candidate], source_fields)
    except FormulaCycle as exc:
        return [], str(exc)
    computed = compute(rows[:limit], [*others, candidate], source_fields)
    values = [row.get(name) for row in computed.rows]
    reasons = computed.invalid.get(name, {})
    problem = None
    if reasons:
        index, reason = next(iter(reasons.items()))
        problem = f"Row {index + 1}: {reason}"
    return values, problem
