"""Bounded Excel formula grammar. The only operands are literals and workbook references."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext

from openpyxl.formula import Tokenizer
from openpyxl.utils import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904, CALENDAR_WINDOWS_1900, from_excel, to_excel

from dbvisual.i18n import current_language, t

from dbvisual.app.measures import summarize
from dbvisual.core.comparison import MISSING, compare, numeric
from dbvisual.core.excel import rectangle
from dbvisual.meta.objects import digest

# Arity limits also keep malformed expressions out of unevaluated branches.
FUNCTIONS = {
    "DATE": (3, 3),
    "ROUND": (2, 2),
    "IF": (2, 3),
    "IFERROR": (2, 2),
    "ABS": (1, 1),
    "SQRT": (1, 1),
    "LOG": (1, 2),
    "LOG10": (1, 1),
    "LN": (1, 1),
    "TANH": (1, 1),
    "PI": (0, 0),
    "POWER": (2, 2),
    "VLOOKUP": (4, 4),
    "XLOOKUP": (3, 5),
    **{op: (1, 255) for op in ("SUM", "MIN", "MAX", "COUNT", "AVERAGE")},
}
PRIORITY = {
    "=": 1,
    "<>": 1,
    "<": 1,
    ">": 1,
    ">=": 1,
    "<=": 1,
    "&": 2,
    "+": 3,
    "-": 3,
    "*": 4,
    "/": 4,
    "^": 5,
}


class Unsupported(ValueError):
    pass


@dataclass(frozen=True)
class Error:
    code: str


@dataclass(frozen=True)
class Blocked:
    reason: str


def scalar(v):
    if isinstance(v, list):
        if len(v) != 1 or len(v[0]) != 1:
            raise Unsupported("range")
        v = v[0][0]
    return v


class _ValueErrorInCell(ValueError):
    """An Excel operand error, distinct from an unsupported formula."""


def number(v):
    if v is None:
        return Decimal(0)
    if isinstance(v, bool):
        return Decimal(int(v))
    if numeric(v):
        return Decimal(str(v))
    if isinstance(v, str):
        text = v.strip()
        if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", text):
            parsed = Decimal(text)
            if abs(parsed.adjusted()) <= 308:
                return parsed
        raise _ValueErrorInCell()
    raise Unsupported("type")


def _reference_index(book):
    return (
        {k.casefold(): k for k in book.sheets},
        {k.casefold(): v for k, v in book.names.items()},
    )


def parse(book, sheet, formula, dependencies, quota, index=None):
    if len(formula) > 8192:
        raise Unsupported("size")
    tokens = iter(t for t in Tokenizer(formula).items if t.type != "WHITE-SPACE")
    token = next(tokens, None)

    def take():
        nonlocal token
        if not token:
            raise Unsupported("syntax")
        t = token
        token = next(tokens, None)
        return t

    tabs, names = index if index is not None else _reference_index(book)

    def reference(name, depth=0, context=sheet):
        if depth > 16:
            raise Unsupported("cycle")
        if "[" in name or "]" in name:
            raise Unsupported("external")
        title, sep, addr = name.rpartition("!")
        title = title.strip("'").replace("''", "'") if sep else context
        tab = tabs.get(title.casefold())
        if not tab:
            raise Unsupported("reference " + name)
        target = names.get((tab + "!" + addr).casefold())
        if not target and not sep:
            target = names.get(addr.casefold())
        if target:
            # A local name may point at another local name or an unqualified
            # address. Resolve both in the defining sheet, even when hidden.
            return reference(target.lstrip("="), depth + 1, tab)
        if not re.fullmatch(
            r"\$?[A-Za-z]{1,3}\$?[1-9]\d{0,6}(:\$?[A-Za-z]{1,3}\$?[1-9]\d{0,6})?", addr
        ):
            raise Unsupported("reference " + name)
        c, r, d, s = rectangle(addr.upper().replace("$", ""))
        quota[0] -= (s - r + 1) * (d - c + 1)
        if quota[0] < 0:
            raise Unsupported("size")
        grid = [
            [f"{tab}!{get_column_letter(j)}{i}" for j in range(c, d + 1)]
            for i in range(r, s + 1)
        ]
        dependencies.update(k for line in grid for k in line)
        return ("ref", grid)

    def expr(minimum=1):
        t = take()
        if t.type == "OPERAND":
            if t.subtype == "RANGE":
                node = reference(t.value)
            elif t.subtype == "NUMBER":
                node = ("value", Decimal(t.value))
            elif t.subtype == "LOGICAL":
                node = ("value", t.value.upper() == "TRUE")
            elif t.subtype == "TEXT":
                node = ("value", t.value[1:-1].replace('""', '"'))
            elif t.subtype == "ERROR" and t.value != "#REF!":
                node = ("value", Error(t.value))
            else:
                raise Unsupported(t.value)
        elif t.type == "OPERATOR-PREFIX" and t.value in ("+", "-"):
            node = (t.value, ("value", Decimal(0)), expr(6))
        elif t.type == "PAREN" and t.subtype == "OPEN":
            node = expr()
            if take().value != ")":
                raise Unsupported("syntax")
        elif t.type == "FUNC" and t.subtype == "OPEN":
            f = t.value[:-1].upper().removeprefix("_XLFN.")
            if f not in FUNCTIONS:
                raise Unsupported(f)
            args = [] if token and token.value == ")" else [expr()]
            while token and token.value == ",":
                take()
                args.append(expr())
            if (
                take().value != ")"
                or not FUNCTIONS[f][0] <= len(args) <= FUNCTIONS[f][1]
            ):
                raise Unsupported(f)
            if f == "DATE":
                args.append(("value", book.calendar))
            node = (f, *args)
        else:
            raise Unsupported("syntax")
        while token:
            if token.value == "%":
                take()
                node = ("/", node, ("value", Decimal(100)))
            elif (
                token.type == "OPERATOR-INFIX"
                and PRIORITY.get(token.value, 0) >= minimum
            ):
                op = take().value
                node = (op, node, expr(PRIORITY[op] + 1))
            else:
                break
        return node

    tree = expr()
    if token:
        raise Unsupported(token.value)
    return tree


def _equal(left, right):
    if isinstance(left, str) and isinstance(right, str):
        return left.casefold() == right.casefold()
    return compare(left, right).status == "match"


def compute(node, get):
    try:
        return _compute(node, get)
    except _ValueErrorInCell:
        return Error("#VALUE!")


def _comparison_value(value, other):
    if value is None:
        value = "" if isinstance(other, str) else False if isinstance(other, bool) else 0
    if numeric(value):
        return 0, number(value)
    if isinstance(value, str):
        return 1, value.casefold()
    if isinstance(value, bool):
        return 2, value
    raise Unsupported("comparison")


def _excel_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(t("grid.true" if value else "grid.false")).upper()
    if isinstance(value, Decimal) and value.is_finite():
        return format(value.normalize(), "f")
    return str(value)


def _compute(node, get):
    op, *args = node
    if op == "ref":
        return [[get(k) for k in line] for line in args[0]]
    if op == "value":
        return args[0]

    def val(i):
        return scalar(compute(args[i], get))

    if op == "PI":
        return Decimal("3.1415926535897932384626433832795028841971693993751")
    first = compute(args[0], get)
    if op == "IFERROR":
        return val(1) if isinstance(scalar(first), Error) else first
    if op == "IF":
        test = scalar(first)
        if isinstance(test, Error):
            return test
        if test is not None and not isinstance(test, bool) and not numeric(test):
            return Error("#VALUE!")
        return val(1) if test else (val(2) if len(args) == 3 else False)
    if op in ("VLOOKUP", "XLOOKUP"):
        key = scalar(first)
        grid = compute(args[1], get)
        if not isinstance(grid, list):
            raise Unsupported("range")
        if op == "VLOOKUP":
            col = number(val(2))
            if (
                val(3) not in (0, False)
                or int(col) != col
                or not 1 <= col <= len(grid[0])
            ):
                raise Unsupported(op)
            return next(
                (row[int(col) - 1] for row in grid if _equal(row[0], key)),
                Error("#N/A"),
            )
        out = compute(args[2], get)
        if (
            (len(args) == 5 and val(4) != 0)
            or not isinstance(out, list)
            or len(out) != len(grid)
            or len(out[0]) != 1
            or len(grid[0]) != 1
        ):
            raise Unsupported(op)
        for i, row in enumerate(grid):
            if _equal(row[0], key):
                return out[i][0]
        return val(3) if len(args) >= 4 else Error("#N/A")
    values = [first] + [compute(arg, get) for arg in args[1:]]
    if op in ("SUM", "MIN", "MAX", "COUNT", "AVERAGE"):
        items = []
        for v in values:
            # Text and logical values in referenced cells are ignored. Direct
            # arguments are coerced, even when they are results of expressions.
            is_reference = isinstance(v, list)
            cells = (e for row in v for e in row) if is_reference else (v,)
            for x in cells:
                if isinstance(x, Error):
                    if op != "COUNT":
                        return x
                elif numeric(x):
                    items.append(number(x))
                elif not is_reference and isinstance(x, (str, bool)):
                    try:
                        items.append(number(x))
                    except _ValueErrorInCell:
                        if op != "COUNT":
                            return Error("#VALUE!")
        result = summarize("avg" if op == "AVERAGE" else op.lower(), items)
        if result is None:
            return Error("#DIV/0!") if op == "AVERAGE" else Decimal(0)
        return result
    values = [scalar(v) for v in values]
    for v in values:
        if isinstance(v, Error):
            return v
    if op == "DATE":
        year, month, day = (int(number(v)) for v in values[:3])
        if not 0 <= year <= 9999:
            return Error("#NUM!")
        if year < 1900:
            year += 1900
        extra, month = divmod(month - 1, 12)
        try:
            start = dt.datetime(year + extra, month + 1, 1)
            epoch = CALENDAR_MAC_1904 if values[3] == 1904 else CALENDAR_WINDOWS_1900
            serial = int(to_excel(start, epoch)) + day - 1
            if not 0 <= serial <= to_excel(dt.datetime(9999, 12, 31), epoch):
                return Error("#NUM!")
            return Decimal(serial)
        except (ValueError, OverflowError):
            return Error("#NUM!")
    if op in ("SQRT", "LOG", "LOG10", "LN", "TANH"):
        x = number(values[0])
        if op == "SQRT":
            return x.sqrt() if x >= 0 else Error("#NUM!")
        if op == "TANH":
            if abs(x) > 100:
                return Decimal(1 if x > 0 else -1)
            e = (2 * x).exp()
            return (e - 1) / (e + 1)
        if x <= 0:
            return Error("#NUM!")
        if op == "LN":
            return x.ln()
        if len(values) == 1:
            return x.log10()
        b = number(values[1])
        if b <= 0:
            return Error("#NUM!")
        if b == 1:
            return Error("#DIV/0!")
        return x.ln() / b.ln()
    if op == "ABS":
        return abs(number(values[0]))
    x, y = values
    if op == "&":
        s = "".join(_excel_text(v) for v in values)
        if len(s) > 32767:
            raise Unsupported("size")
        return s
    if op in ("=", "<>", "<", "<=", ">", ">="):
        x, y = _comparison_value(x, y), _comparison_value(y, x)
        if op in ("=", "<>"):
            return (x == y) == (op == "=")
    else:
        x, y = number(x), number(y)
    if op in ("^", "POWER"):
        if abs(y) > 100:
            raise Unsupported("^")
        if x == 0 and y <= 0:
            return Error("#NUM!" if y == 0 else "#DIV/0!")
        if x < 0 and int(y) != y:
            return Error("#NUM!")
        return x**y
    if op == "ROUND":
        if abs(y) > 100:
            raise Unsupported("ROUND")
        return x.quantize(Decimal(1).scaleb(-int(y)), rounding=ROUND_HALF_UP)
    if op == "/" and not y:
        return Error("#DIV/0!")
    return {
        "+": lambda: x + y,
        "-": lambda: x - y,
        "*": lambda: x * y,
        "/": lambda: x / y,
        "<": lambda: x < y,
        ">": lambda: x > y,
        "<=": lambda: x <= y,
        ">=": lambda: x >= y,
    }[op]()


class Calculation:
    def __init__(self, book, inputs=None, overrides=None, cancel=None):
        self.book = book
        self.values = dict(inputs or {})
        self.formulas = {
            s.name + "!" + a: c.formula
            for s in book.sheets.values()
            for a, c in s.cells.items()
            if c.formula
        }
        for key, f in (overrides or {}).items():
            if key not in self.formulas or not f.startswith("="):
                raise ValueError(key)
            self.formulas[key] = f
        if self.values.keys() & self.formulas.keys():
            raise ValueError("protected")
        self.revision = digest(
            [
                book.sha256,
                current_language() if any("&" in f for f in self.formulas.values()) else None,
                self.formulas,
                sorted((k, type(v).__name__, repr(v)) for k, v in self.values.items()),
            ]
        )
        self.dependencies = {}
        self.trees = {}
        quota = [1500000]
        index = _reference_index(book)
        for addr, formula in self.formulas.items():
            if cancel:
                cancel.check()
            deps = self.dependencies[addr] = set()
            try:
                self.trees[addr] = parse(
                    book, addr.rsplit("!", 1)[0], formula, deps, quota, index
                )
            except Exception as e:
                self.values[addr] = Blocked(str(e)[:160] or "syntax")
        with localcontext() as ctx:
            ctx.prec = 76
            ctx.Emax = 1000
            ctx.Emin = -1000
            for addr in self.trees:
                if addr not in self.values:
                    self._calculate(addr, cancel)

    def _calculate(self, root, cancel):
        """Visit dependencies before their consumers without using the Python call stack."""
        active = {root}
        stack = [(root, iter(self.dependencies[root]))]
        while stack:
            if cancel:
                cancel.check()
            addr, remaining = stack[-1]
            for dep in remaining:
                if dep in self.values or dep not in self.trees:
                    continue
                if dep in active:
                    # Only this path is cyclic. Keep independent calculations usable.
                    self.values[dep] = Blocked("cycle " + dep)
                    continue
                active.add(dep)
                stack.append((dep, iter(self.dependencies[dep])))
                break
            else:
                stack.pop()
                active.remove(addr)
                if addr not in self.values:
                    self.values[addr] = self._evaluate(addr)

    def _operand(self, addr):
        value = self.get(addr)
        if isinstance(value, (dt.date, dt.time)):
            epoch = CALENDAR_MAC_1904 if self.book.calendar == 1904 else CALENDAR_WINDOWS_1900
            return Decimal(str(to_excel(value, epoch)))
        return value

    def stored_value(self, addr, kind):
        """Keep date arithmetic in workbook serials until the SQL boundary."""
        value = self.get(addr)
        if kind not in {"timestamp", "date", "time"} or not numeric(value):
            return value
        epoch = CALENDAR_MAC_1904 if self.book.calendar == 1904 else CALENDAR_WINDOWS_1900
        if (self.book.calendar == 1900 and 60 <= value < 61) or not 0 <= value < 2958466:
            raise ValueError("date")
        if kind == "time" and not value < 1:
            raise ValueError("time")
        if kind == "date" and int(value) != value:
            raise ValueError("date")
        result = from_excel(float(value), epoch)
        if isinstance(result, dt.time) and kind != "time":
            if self.book.calendar != 1904:
                raise ValueError("date")
            result = dt.datetime.combine(epoch.date(), result)
        return result.date() if kind == "date" else result

    def get(self, addr):
        if addr in self.values:
            return self.values[addr]
        if addr in self.formulas:
            # Never substitute a cached Excel result for an unevaluated formula.
            return Blocked("unresolved " + addr)
        cell = self.book.cell(addr)
        if cell.status == "error":
            return Error(str(cell.value))
        if cell.status == "date":
            return Blocked("date " + addr)
        return cell.value

    def _evaluate(self, addr):
        try:
            for dep in sorted(self.dependencies[addr]):
                v = self.get(dep)
                if isinstance(v, Blocked):
                    return Blocked((dep + " · " + v.reason)[:200])
            out = scalar(compute(self.trees[addr], self._operand))
            if out is None:
                out = Decimal(0)
            if numeric(out) and not Decimal(str(out)).is_finite():
                raise Unsupported("non-finite")
        except Exception as e:
            out = Blocked(str(e)[:160] or "syntax")
        return out

    def matrix(
        self, expected=None, *, case="", units=None, excluded=(), absolute=0, relative=0
    ):
        expected = expected or {}
        series = set()
        budget = [250000]
        index = _reference_index(self.book)
        for ws in self.book.sheets.values():
            for refs in ws.charts:
                for ref in refs:
                    try:
                        parse(self.book, ws.name, "=" + ref.lstrip("="), series, budget, index)
                    except Exception:
                        series.add(ref)
        for key in dict.fromkeys([*self.formulas, *sorted(series), *expected]):
            try:
                cell = self.book.cell(key)
                actual = self.get(key)
            except (KeyError, ValueError):
                cell = None
                actual = Blocked(key)
            ref = expected.get(key, MISSING)
            if isinstance(ref, dict) and set(ref) == {"error"}:
                ref = Error(ref["error"])
            diff = compare(ref, actual, absolute, relative)
            status = diff.status
            if key in excluded:
                status = "excluded"
            elif isinstance(actual, Blocked):
                status = "unresolved"
            elif isinstance(actual, Error) and ref is MISSING:
                status = "error"
            elif (
                isinstance(actual, Error) != isinstance(ref, Error)
                and ref is not MISSING
            ):
                status = "different"
            yield {
                "address": key,
                "case": case,
                "unit": (units or {}).get(key, ""),
                "formula": self.formulas.get(key, ""),
                "cached": str(cell.value) if cell and cell.value is not None else "",
                "expected": "" if ref is MISSING else str(ref),
                "actual": str(actual),
                "difference": "" if diff.delta is None else str(diff.delta),
                "tolerance": "" if diff.tolerance is None else str(diff.tolerance),
                "status": status,
                "revision": self.revision,
                "series": key in series,
                "dependencies": ", ".join(sorted(self.dependencies.get(key, ()))),
            }
