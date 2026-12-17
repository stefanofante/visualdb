"""Calendar comparisons and breakdowns for displayed dashboard revisions."""

from __future__ import annotations

import ast
from collections import defaultdict
from datetime import date
from decimal import Decimal

from dbvisual.app.measures import evaluate, parse
from dbvisual.app.numeric import exact_sum
from dbvisual.core.comparison import compare


def typed(value):
    return type(value).__name__, value


def select(rows, links):
    def matches(row):
        return all(
            field in row
            and any(compare(key, row[field]).status == "match" for key in selected)
            for field, selected in links.values()
        )

    return [r for r in rows if matches(r)]


def month_key(v):
    if isinstance(v, date):
        return v.year * 12 + v.month - 1
    text = str(v)
    day = date.fromisoformat(text[:10] if len(text) > 7 else text + "-01")
    return day.year * 12 + day.month - 1


def periods(settings, rows):
    groups = defaultdict(list)
    for row in rows:
        stamp = row[settings.period]
        if stamp is not None:
            groups[month_key(stamp)].append(row)
    if not groups:
        return [], [], [], "missing"
    last = max(groups)
    prev = last - 1
    if settings.comparison == "year":
        prev = last - 12
    if settings.comparison == "available":
        prev = max((k for k in groups if k < last), default=prev)
    if settings.comparison == "range":
        first, end = (
            month_key(settings.reference_from),
            month_key(settings.reference_to),
        )
        if end < first or end - first >= 1200:
            raise ValueError("range")
        prev = first
        current = [last - n for n in reversed(range(end - first + 1))]
        baseline = list(range(first, end + 1))
    else:
        baseline, current = [prev], [last]
    available = lambda ids: [row for k in ids for row in groups.get(k, ())]
    status = "" if all(k in groups for k in [*current, *baseline]) else "incomplete"
    now, before = available(current), available(baseline)
    if not before:
        status = "missing"
    return (
        now,
        before,
        [(f"{k // 12:04}-{k % 12 + 1:02}", groups[k]) for k in sorted(groups)],
        status,
    )


def breakdown(current, reference, field, compute):
    sides = []
    for records in (current, reference):
        groups = defaultdict(list)
        for row in records:
            groups[typed(row[field])].append(row)
        sides.append(groups)
    a, b = sides
    parts = []
    for key in a.keys() | b.keys():
        now = compute(a[key]) if key in a else 0
        before = compute(b[key]) if key in b else 0
        if now is None or before is None:
            return []
        parts.append(
            {
                "key": key[1],
                "previous": before,
                "current": now,
                "delta": exact_sum([now, Decimal(before).copy_negate()]),
                "state": "new" if key not in b else "absent" if key not in a else "",
            }
        )
    return sorted(parts, key=lambda p: (-abs(p["delta"]), repr(p["key"])))


def ratio_parts(metric):
    """Split an aggregate ratio, retaining the exact source text of both bases."""
    if metric.level != "group":
        return None
    formula = metric.expression.strip()
    parse(formula)
    node = ast.parse(formula, mode="eval").body
    scale = False

    def factor(t):
        if isinstance(t, ast.BinOp) and isinstance(t.op, ast.Mult):
            for value, part in ((t.left, t.right), (t.right, t.left)):
                if isinstance(value, ast.Constant) and value.value == 100:
                    return part
        return None

    outer = factor(node)
    if outer is not None:
        node = outer
        scale = True
    if not isinstance(node, ast.BinOp) or not isinstance(node.op, ast.Div):
        return None
    left = node.left
    if not scale:
        part = factor(left)
        if part is not None:
            left = part
            scale = True
    return (
        ast.get_source_segment(formula, left),
        ast.get_source_segment(formula, node.right),
        scale,
    )


def ratio_bases(metric, catalog, reading, parts):
    from dbvisual.app.measures import names

    bases = []
    for expression in parts[:2]:
        operands = {name: metric.operands[name] for name in names(parse(expression))}
        temp = metric.model_copy(
            update={"expression": expression, "operands": operands, "unit": ""}
        )
        data = {**catalog, temp.id: temp}
        tree = parse(expression)
        label = tree[1][1] if tree[0] == "sum" and tree[1][0] == "name" else expression
        bases.append(
            {
                "key": label,
                "previous": evaluate(data, temp.id, reading.baseline).value,
                "current": evaluate(data, temp.id, reading.current).value,
            }
        )
    return bases


def explain(
    reading,
    settings,
    compute,
    *,
    catalog=None,
    metric=None,
    partial=False,
    additive=True,
):
    if partial:
        reading.coverage = "partial"
    if reading.coverage or reading.delta is None or not reading.baseline:
        return
    if metric:
        tree = parse(metric.expression)
        parts = ratio_parts(metric)
        if parts:
            reading.bases = ratio_bases(metric, catalog, reading, parts)
            reading.points_delta = reading.delta if parts[2] else reading.delta * 100
            return
        additive = (metric.level == "row" and metric.aggregation == "sum") or tree[
            0
        ] in ("sum", "count", "rows")
    if additive and settings.by:
        rows = breakdown(reading.current, reading.baseline, settings.by, compute)
        if rows and exact_sum([r["delta"] for r in rows]) == reading.delta:
            reading.contributions = rows


def link_values(result, index):
    element = result.element
    if not element.link_field or not element.link_targets:
        return {}
    if not 0 <= index < len(result.plot.lineage):
        return {}
    points = result.plot.lineage[index]["indexes"]
    keys = {}
    if result.indexes is not None:
        points = [j for index in points for j in result.indexes[index]]
    for i in points:
        value = result.revision.rows[i][element.link_field]
        if value is not None:
            keys[typed(value)] = value
    if not keys:
        return {}
    return {
        target: (field, list(keys.values()))
        for target, field in element.link_targets.items()
    }


def measured_series(book, metric, analysis, revision):
    from dbvisual.app.analysis.charts import field_name
    from dbvisual.app.analysis.dataset import build_revision
    from dbvisual.app.analysis.model import FieldRef, Series

    # Check the whole displayed revision before partitioning. A join can put
    # copies of one source key in different categories, each unique in isolation.
    identified = [k for k in revision.keys if k is not None]
    if identified and (
        len(identified) != len(revision.rows) or len(set(identified)) != len(identified)
    ):
        raise ValueError("grain")
    a = analysis.model_copy(deep=True)
    if not a.chart.x:
        raise ValueError("x")
    field = field_name(a.chart.x, a)
    groups = defaultdict(list)
    for i, row in enumerate(revision.rows):
        groups[typed(row.get(field))].append(i)
    points = []
    lineage = []
    y = metric.name if metric.name != field else "Σ " + metric.name
    for (_, v), ids in groups.items():
        result = evaluate(book, metric.id, [revision.rows[i] for i in ids])
        points.append({field: v, y: result.value})
        lineage.append(ids)
    a.chart.x = FieldRef.source(field)
    a.chart.x_keys = []
    a.chart.x_label = None
    a.chart.split_by = None
    a.chart.series = [Series(y=FieldRef.source(y), name=metric.name)]
    a.formulas = []
    data = build_revision(
        points, [field, y], key_fields=[], formulas=[], truncated=revision.truncated
    )
    return data, a, lineage
