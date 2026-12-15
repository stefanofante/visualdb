"""Safe, limited expression evaluator for calculated columns.

Formulas reference other columns of the same row by name and support a small
whitelist of operators and functions. Arbitrary code execution is impossible:
the AST is walked and any node outside the whitelist is rejected (no attribute
access, no arbitrary calls, no names other than provided columns / functions).

Two ways of treating an empty input exist:

* ``evaluate(expr, row)`` - the original behaviour used by sheet formula
  columns and submit rules: arithmetic on ``None`` is an error.
* ``evaluate(expr, row, missing=True)`` - used by live analysis: a missing
  input makes the result missing (``None``) instead of failing, unless a
  function that handles it is used (``coalesce``, ``is_missing``, ``if`` with a
  missing-aware test). Division by zero and domain errors are still errors and
  are reported with their reason.

Evaluation is bounded: expression length, exponent size, integer and sequence
sizes are limited, so a formula cannot exhaust memory or time.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import ast
import math
import operator
import re
from collections.abc import Callable
from functools import lru_cache
from typing import Any

# Allowed binary / unary / comparison operators.
_BIN_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS: dict[type, Callable[[Any], Any]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
    ast.Not: operator.not_,
}
_CMP_OPS: dict[type, Callable[[Any, Any], Any]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}

# Whitelisted callables usable inside formulas.
_FUNCS: dict[str, Callable[..., Any]] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": lambda *a: sum(a[0]) if len(a) == 1 and _iterable(a[0]) else sum(a),
    "len": len,
    "int": int,
    "float": float,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "log": math.log,  # natural logarithm
    "ln": math.log,
    "log10": math.log10,
    "pow": math.pow,
}

# Functions that receive missing (None) arguments instead of propagating them.
_MISSING_AWARE = {"coalesce", "is_missing"}


def _coalesce(*values: Any) -> Any:
    """First argument that is not missing (None when all are)."""
    return next((v for v in values if v is not None), None)


_FUNCS["coalesce"] = _coalesce
_FUNCS["is_missing"] = lambda value: value is None


def _iterable(value: Any) -> bool:
    try:
        iter(value)
        return not isinstance(value, (str, bytes))
    except TypeError:
        return False


class FormulaError(ValueError):
    """Raised when a formula is invalid or uses a disallowed construct."""


def _num(value: Any) -> Any:
    """Coerce canonical decimal text to float, preserving identifiers as text."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str) and not re.fullmatch(
        r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value
    ):
        return value
    try:
        return float(value)
    except (TypeError, ValueError):
        return value


def _eval(node: ast.AST, row: dict[str, Any], missing: bool = False) -> Any:
    """Evaluate ``node``; with ``missing`` a None operand yields None."""
    if isinstance(node, ast.Expression):
        return _eval(node.body, row, missing)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id in row:
            return _num(row[node.id])
        if node.id in ("None", "null"):
            return None
        raise FormulaError(
            tr("formula.unknown_column_node_id_r_43f2be", node_id=node.id)
        )
    if isinstance(node, ast.BinOp):
        op = _BIN_OPS.get(type(node.op))
        if op is None:
            raise FormulaError(tr("formula.operator_not_allowed_ee2106"))
        left, right = _eval(node.left, row, missing), _eval(node.right, row, missing)
        if missing and (left is None or right is None):
            return None
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and right == 0:
            raise FormulaError(tr("formula.division_by_zero_729da4"))
        if isinstance(node.op, ast.Pow) and isinstance(right, (int, float)):
            if abs(right) > 1024 or (
                isinstance(left, int) and left.bit_length() * max(right, 0) > 65536
            ):
                raise FormulaError(
                    tr("formula.exponent_exceeds_the_formula_limit_53453f")
                )
        if isinstance(node.op, ast.Mult):
            for seq, count in ((left, right), (right, left)):
                if (
                    isinstance(seq, (str, bytes, tuple, list))
                    and isinstance(count, int)
                    and len(seq) * count > 65536
                ):
                    raise FormulaError(
                        tr("formula.result_exceeds_the_formula_size_limit_a8c8ff")
                    )
        if isinstance(node.op, ast.Mod) and isinstance(left, (str, bytes)):
            raise FormulaError(
                tr("formula.string_formatting_is_not_a_formula_operator_723c72")
            )
        value = op(left, right)
        if isinstance(value, int) and value.bit_length() > 65536:
            raise FormulaError(
                tr("formula.integer_exceeds_the_formula_size_limit_65d716")
            )
        if isinstance(value, (str, list, bytes, tuple)) and len(value) > 65536:
            raise FormulaError(
                tr("formula.result_exceeds_the_formula_size_limit_a8c8ff")
            )
        return value
    if isinstance(node, ast.UnaryOp):
        unary = _UNARY_OPS.get(type(node.op))
        if unary is None:
            raise FormulaError(tr("formula.unary_operator_not_allowed_42521a"))
        operand = _eval(node.operand, row, missing)
        if missing and operand is None and not isinstance(node.op, ast.Not):
            return None
        return unary(operand)
    if isinstance(node, ast.BoolOp):
        values = (_eval(v, row, missing) for v in node.values)
        if isinstance(node.op, ast.And):
            return all(values)
        return any(values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, row, missing)
        for op_node, comparator in zip(node.ops, node.comparators):
            cmp = _CMP_OPS.get(type(op_node))
            if cmp is None:
                raise FormulaError(tr("formula.comparison_not_allowed_674461"))
            right = _eval(comparator, row, missing)
            if missing and (left is None or right is None):
                # ``x == None`` style tests stay possible through is_missing().
                return None
            if not cmp(left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.IfExp):
        return (
            _eval(node.body, row, missing)
            if _eval(node.test, row, missing)
            else _eval(node.orelse, row, missing)
        )
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS:
            raise FormulaError(tr("formula.function_not_allowed_e4cd8d"))
        if node.keywords:
            raise FormulaError(tr("formula.keyword_arguments_not_allowed_028fae"))
        args = [_eval(a, row, missing) for a in node.args]
        if (
            missing
            and node.func.id not in _MISSING_AWARE
            and any(a is None for a in args)
        ):
            return None
        return _FUNCS[node.func.id](*args)
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_eval(e, row, missing) for e in node.elts]
    raise FormulaError(tr("formula.expression_not_allowed_f8139c"))


@lru_cache(maxsize=512)
def parse(expression: str) -> ast.Expression:
    """Parse ``expression`` once; the tree is reused for every row.

    Raises :class:`FormulaError` for text that is too long or not an expression.
    """
    if len(expression) > 8192:
        raise FormulaError(tr("formula.formula_is_too_long_2b1d74"))
    try:
        return ast.parse(expression, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise FormulaError(tr("formula.invalid_syntax_exc_27ba94", exc=exc)) from exc


def names_used(expression: str) -> set[str]:
    """The column names an expression reads (function names are not columns)."""
    tree = parse(expression)
    called = {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    return used - (called & set(_FUNCS)) - {"None", "null"}


def validate_expression(expression: str) -> None:
    """Check all branches without depending on the values of the preview rows."""
    allowed = (ast.Expression, ast.Constant, ast.Name, ast.Load, ast.BinOp, ast.UnaryOp,
               ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.IfExp, ast.Call, ast.List,
               ast.Tuple, *_BIN_OPS, *_UNARY_OPS, *_CMP_OPS)
    for node in ast.walk(parse(expression)):
        if not isinstance(node, allowed):
            raise FormulaError(tr("formula.expression_not_allowed_f8139c"))
        if isinstance(node, ast.Call) and (
            not isinstance(node.func, ast.Name) or node.func.id not in _FUNCS or node.keywords
        ):
            raise FormulaError(tr("formula.function_not_allowed_e4cd8d"))


def function_names() -> list[str]:
    """The functions a formula may call, for the editor's help."""
    return sorted(_FUNCS)


def evaluate(expression: str, row: dict[str, Any], *, missing: bool = False) -> Any:
    """Evaluate ``expression`` against ``row`` (column name -> value).

    With ``missing=True`` an empty input gives an empty result (see the module
    docstring). Raises :class:`FormulaError` for invalid or disallowed
    expressions and for values outside a function's domain.
    """
    tree = parse(expression)
    try:
        return _eval(tree, row, missing)
    except FormulaError:
        raise
    except ZeroDivisionError:
        raise FormulaError(tr("formula.division_by_zero_729da4")) from None
    except (ArithmeticError, TypeError, ValueError, RecursionError) as exc:
        raise FormulaError(_reason(exc)) from exc


def _reason(exc: Exception) -> str:
    """A user-facing reason for a failed evaluation."""
    text = str(exc)
    # math.log(0), math.sqrt(-1): the wording differs between Python versions.
    if isinstance(exc, ValueError) and ("math domain" in text or "expected a" in text):
        return "A function received a value outside its domain (e.g. log of 0)."
    if isinstance(exc, OverflowError):
        return tr("formula.0631b722b6be")
    return str(exc)
