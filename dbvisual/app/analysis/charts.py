"""Turn a result revision and a chart description into what is drawn (LA-04, 07-09).

:func:`build_plot` returns a :class:`Plot`: the ECharts option, the notes shown
under the chart (what was excluded and why, which methods were used) and the
table of plotted points, which is also what an export of the chart's data
contains. Everything numerical is computed here, in Python, from the same
revision the statistics and the exports use; the chart library only draws.

Conventions
    * Category order is the order of first appearance in the result, so the
      editor's sort decides it. Numeric and date axes use real spacing and their
      own order, whatever the sort.
    * A value becomes ``float`` here and nowhere earlier.
    * Anything that cannot be drawn is counted and explained, never clamped:
      non-positive values on a logarithmic axis, negative pie slices, points
      outside a trend model's domain, missing uncertainties.
    * A trend is fitted to the points shown for its series, raw or grouped, and
      the note says which.
"""

from __future__ import annotations

from dbvisual.i18n import t as tr

import json
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from dbvisual.app.analysis.dataset import Revision, key_part
from dbvisual.app.analysis.model import (
    AnalysisSpec,
    Chart,
    FieldRef,
    Series,
    Uncertainty,
)
from dbvisual.app.analysis.trend import fit
from dbvisual.app.analysis.uncertainty import (
    METHOD_LABELS,
    Interval,
    interval,
    replicate_interval,
)
from dbvisual.app.numeric import aggregate, to_number

_AGGREGATE_LABELS = {
    "sum": tr("reports.sum_e9dff3"),
    "mean": tr("charts.5f00f7a0a9f5"),
    "median": tr("charts.09f3246f599a"),
    "min": tr("charts.bd164fdac82c"),
    "max": tr("charts.e77a31599e99"),
    "count": tr("reports.count_ee9f38"),
}

# Draws one error bar (a line with caps) in data coordinates. The data item is
# [position, lower, upper]; ``vertical`` is baked in per series.
_ERROR_BAR_JS = """
(params, api) => {
  const vertical = %s;
  const pos = api.value(0), lo = api.value(1), hi = api.value(2);
  const a = api.coord(vertical ? [pos, lo] : [lo, pos]);
  const b = api.coord(vertical ? [pos, hi] : [hi, pos]);
  const cap = 5;
  const style = { stroke: api.visual('color'), lineWidth: 1.5, fill: null };
  const line = (x1, y1, x2, y2) => ({ type: 'line', shape: { x1, y1, x2, y2 }, style });
  return {
    type: 'group',
    children: vertical
      ? [line(a[0], a[1], b[0], b[1]),
         line(a[0] - cap, a[1], a[0] + cap, a[1]),
         line(b[0] - cap, b[1], b[0] + cap, b[1])]
      : [line(a[0], a[1], b[0], b[1]),
         line(a[0], a[1] - cap, a[0], a[1] + cap),
         line(b[0], b[1] - cap, b[0], b[1] + cap)],
  };
}
"""


@dataclass
class Plot:
    """A drawable chart with its explanations and its data."""

    option: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    empty_reason: str = ""  # set when there is nothing to draw
    # One dict per plotted point: series, x, y, lower, upper, key, label.
    table: list[dict[str, Any]] = field(default_factory=list)
    # (series id, caption) choices when a pie has several candidate series.
    pie_choices: list[tuple[str, str]] = field(default_factory=list)
    # Parallel to table: exact source-result indexes, never reconstructed by value.
    lineage: list[dict[str, Any]] = field(default_factory=list)
    context: list[str] = field(default_factory=list)


def field_name(ref: FieldRef | None, analysis: AnalysisSpec) -> str | None:
    """The row key a reference points at, or ``None`` when it does not resolve."""
    if ref is None:
        return None
    if ref.kind == "source":
        return ref.ref
    formula = analysis.formula_by_id(ref.ref)
    return formula.name if formula else None


def _axis_title(title: str, unit: str, fallback: str) -> str:
    text = title or fallback
    return f"{text} ({unit})" if unit else text


def _x_kind(values: list[Any]) -> str:
    """``number``, ``time`` or ``category`` from the values present."""
    present = [v for v in values if v is not None and v != ""]
    if present and all(isinstance(v, (date, datetime)) for v in present):
        return "time"
    if present and all(
        to_number(v) is not None and not isinstance(v, (str, bool)) for v in present
    ):
        return "number"
    return "category"


def _time_ms(value: date | datetime) -> float:
    moment = (
        value
        if isinstance(value, datetime)
        else datetime(value.year, value.month, value.day)
    )
    return moment.timestamp() * 1000


def _format(value: float | None, decimals: int | None) -> str:
    if value is None:
        return ""
    if decimals is None:
        return f"{value:.6g}"
    return f"{value:,.{decimals}f}"


@dataclass
class _Point:
    """One plotted observation or group."""

    x: Any  # category text, number, or epoch milliseconds
    y: float | None
    key: str | None  # row key (raw) or group key (aggregated)
    raw_x: Any = None
    span: Interval | None = None
    span_note: str = ""
    n: int = 1  # observations behind this point
    row: dict[str, Any] | None = None
    indexes: tuple[int, ...] = ()


def _series_points(
    revision: Revision,
    series: Series,
    analysis: AnalysisSpec,
    x_name: str | None,
    kind: str,
    rows: list[int],
    grouped: bool,
    labels: dict | None = None,
) -> tuple[list[_Point], list[str]]:
    """Points of one series over ``rows`` (indexes into the revision)."""
    notes: list[str] = []
    y_name = field_name(series.y, analysis)
    replicate = series.uncertainty.kind in ("sd", "sem", "ci")
    invalid = revision.invalid.get(y_name or "", {})
    points: list[_Point] = []

    from dbvisual.app.grouping import Level, marker as typed, token

    chart = analysis.chart
    level = (
        Level(
            tuple(
                dict.fromkeys(
                    [x_name, *[field_name(k, analysis) for k in chart.x_keys]]
                )
            ),
            field_name(chart.x_label, analysis) or "",
        )
        if x_name
        else None
    )
    labels = labels or {}

    def x_of(value: Any) -> Any:
        if kind == "time":
            return _time_ms(value)
        if kind == "number":
            return float(to_number(value))
        return labels.get(
            typed(value), "(empty)" if value is None or value == "" else str(value)
        )

    if not grouped:
        skipped = 0
        for index in rows:
            row = revision.rows[index]
            raw_x = (
                level.extract(row)
                if level and kind == "category"
                else row.get(x_name)
                if x_name
                else index + 1
            )
            y = to_number(row.get(y_name))
            if (raw_x is None and kind != "category") or y is None or index in invalid:
                skipped += 1
                continue
            points.append(
                _Point(
                    x_of(raw_x) if x_name else index + 1,
                    float(y),
                    revision.keys[index],
                    raw_x,
                    row=row,
                    indexes=(index,),
                )
            )
        if skipped:
            notes.append(tr("charts.d7b876946302", skipped=skipped))
        return points, notes

    groups: dict[Any, list[int]] = {}
    order: list[Any] = []
    for index in rows:
        raw_x = (
            level.extract(revision.rows[index])
            if level and kind == "category"
            else revision.rows[index].get(x_name)
        )
        if raw_x is None and kind != "category":
            continue
        marker = typed(raw_x)
        if marker not in groups:
            groups[marker] = []
            order.append(raw_x)
        groups[marker].append(index)
    how = (
        "mean"
        if replicate
        else ("sum" if series.aggregate == "none" else series.aggregate)
    )
    without_value = 0  # rows whose value is missing or invalid
    empty_groups: list[str] = []  # categories left with no value at all
    for raw_x in order:
        indexes = groups[typed(raw_x)]
        cells = [
            None if i in invalid else revision.rows[i].get(y_name) for i in indexes
        ]
        numbers = [n for n in (to_number(c) for c in cells) if n is not None]
        without_value += len(cells) - len(numbers)
        if not numbers and how != "count":
            empty_groups.append(str(x_of(raw_x) if kind == "category" else raw_x))
        point = _Point(
            x_of(raw_x),
            None,
            token(raw_x)
            if (chart.x_keys or chart.x_label)
            else json.dumps(
                [key_part(raw_x)], ensure_ascii=False, separators=(",", ":")
            ),
            x_of(raw_x) if kind == "category" else raw_x,
            n=len(numbers),
            row=revision.rows[indexes[0]],
            indexes=tuple(indexes),
        )
        if replicate:
            stats = replicate_interval(
                cells, series.uncertainty.kind, series.uncertainty.level
            )
            point.y, point.span, point.span_note = (
                stats.mean,
                stats.interval,
                stats.reason,
            )
        elif how == "count":
            point.y = float(sum(c is not None for c in cells))
        elif numbers:
            point.y = float(aggregate(numbers, "avg" if how == "mean" else how))  # type: ignore[arg-type]
            if how == "median":
                ordered = sorted(numbers)
                middle = len(ordered) // 2
                point.y = float(
                    ordered[middle]
                    if len(ordered) % 2
                    else (ordered[middle - 1] + ordered[middle]) / 2
                )
        if point.y is not None:
            points.append(point)
    # A missing value is never drawn as zero: say what was left out.
    if empty_groups:
        listed = ", ".join(empty_groups[:5]) + ("…" if len(empty_groups) > 5 else "")
        notes.append(tr("charts.6f9a796da4b8", listed=listed))
    elif without_value and how != "count":
        notes.append(tr("charts.5eb29abe3c7f", without_value=without_value))
    return points, notes


def _supplied_span(
    uncertainty: Uncertainty, point: _Point, analysis: AnalysisSpec, value: float | None
) -> Interval | None:
    """Interval of a user-supplied uncertainty for one point."""
    if uncertainty.kind in ("none", "sd", "sem", "ci") or point.row is None:
        return None
    cell = lambda ref: point.row.get(field_name(ref, analysis) or "")  # noqa: E731
    return interval(
        uncertainty.kind,
        value,
        amount=uncertainty.amount,
        minus=cell(uncertainty.minus),
        plus=cell(uncertainty.plus),
        lower=cell(uncertainty.lower),
        upper=cell(uncertainty.upper),
    )


def _labels(
    series: Series, points: list[_Point], unit: str, total: float | None
) -> dict[int, dict]:
    """Label options per point index, chosen by the series' label mode."""
    config = series.labels
    if config.mode == "none" or not points:
        return {}
    pins = {pin.key: pin for pin in config.pins}
    if config.mode == "all":
        chosen = set(range(len(points)))
    elif config.mode == "last":
        chosen = {len(points) - 1}
    elif config.mode == "extrema":
        ys = [p.y for p in points]
        chosen = {ys.index(max(ys)), ys.index(min(ys))}
    else:  # pinned: by data key, so a re-sort cannot move a label to another row
        chosen = {i for i, p in enumerate(points) if p.key in pins}
    result = {}
    for index in chosen:
        point = points[index]
        if config.content == "category":
            text = str(point.raw_x)
        elif config.content in ("percent", "category_value_percent") and total:
            text = f"{100 * point.y / total:.{config.decimals if config.decimals is not None else 1}f}%"
            if config.content == "category_value_percent":
                amount = _format(point.y, None) + (f" {unit}" if unit else "")
                text = f"{point.raw_x}: {amount} ({text})"
        elif config.content == "field" and point.row is not None:
            text = str(point.row.get(config.field.ref if config.field else "", ""))
        else:
            text = _format(point.y, config.decimals)
            if unit and config.show_unit:
                text += f" {unit}"
        label: dict[str, Any] = {"show": True, "formatter": text}
        pin = pins.get(point.key or "")
        if pin and (pin.dx or pin.dy):
            label["offset"] = [pin.dx, pin.dy]
        result[index] = label
    return result


def _build_plot(revision: Revision, analysis: AnalysisSpec) -> Plot:
    """Build the chart of ``analysis`` from ``revision``."""
    chart: Chart = analysis.chart
    plot = Plot()
    if not chart.series:
        plot.empty_reason = tr("charts.84e062dff4c8")
        return plot
    if revision.count == 0:
        plot.empty_reason = tr("charts.7a3127358fe8")
        return plot
    if chart.type == "histogram":
        return _histogram(revision, analysis, plot)

    x_name = field_name(chart.x, analysis)
    if x_name is None and chart.type in ("column", "bar", "pie"):
        plot.empty_reason = tr("charts.715901ac6b45")
        return plot
    x_values = [row.get(x_name) for row in revision.rows] if x_name else []
    kind = _x_kind(x_values) if x_name else "number"
    if chart.type in ("column", "bar", "pie"):
        kind = "category"
    if chart.type == "scatter" and kind == "category":
        plot.empty_reason = tr("charts.848be34aa2e1")
        return plot
    grouped_axis = chart.type in ("column", "bar", "pie") or kind == "category"

    axis_labels = {}
    if x_name and kind == "category":
        from dbvisual.app.grouping import Level, captions

        level = Level(
            tuple(
                dict.fromkeys(
                    [x_name, *[field_name(k, analysis) for k in chart.x_keys]]
                )
            ),
            field_name(chart.x_label, analysis) or "",
        )
        axis_labels = captions(revision.rows, level)
    split_name = field_name(chart.split_by, analysis)
    parts: list[tuple[str, list[int]]] = [("", list(range(revision.count)))]
    if split_name:
        from dbvisual.app.grouping import captions, marker

        names = captions(revision.rows, split_name)
        buckets: dict[str, list[int]] = {}
        for index, row in enumerate(revision.rows):
            buckets.setdefault(names[marker(row.get(split_name))], []).append(index)
        parts = list(buckets.items())

    horizontal = chart.type == "bar"
    y_unit = chart.y_axis.unit
    drawn: list[dict[str, Any]] = []
    categories: list[str] = []
    for series in chart.series:
        y_name = field_name(series.y, analysis)
        if y_name is None:
            plot.notes.append(tr("charts.d1b63a066425"))
            continue
        unit = y_unit or revision.units.get(y_name, "")
        replicate = series.uncertainty.kind in ("sd", "sem", "ci")
        grouped = grouped_axis or replicate or series.aggregate != "none"
        for part_name, rows in parts:
            points, notes = _series_points(
                revision, series, analysis, x_name, kind, rows, grouped, axis_labels
            )
            plot.notes.extend(notes)
            if kind != "category":
                points.sort(key=lambda p: p.x)
            name = series.name or y_name
            if series.aggregate != "none" and not replicate:
                name = tr(
                    "charts.67af42e5797c",
                    AGGREGATE_LABELS_series_aggregate=_AGGREGATE_LABELS[
                        series.aggregate
                    ],
                    name=name,
                )
            if replicate:
                name = tr("charts.9b4e48246da2", name=name)
            if part_name:
                name = f"{name} · {part_name}"
            drawn.append(
                {
                    "series": series,
                    "name": name,
                    "points": points,
                    "unit": unit,
                    "grouped": grouped,
                }
            )
            for point in points:
                if kind == "category" and point.x not in categories:
                    categories.append(point.x)

    if not any(entry["points"] for entry in drawn):
        plot.empty_reason = tr("charts.b9938a2b8064")
        return plot
    if chart.type == "pie":
        return _pie(chart, drawn, plot)

    log_y, log_x = chart.y_axis.log, chart.x_axis.log and kind == "number"
    series_options: list[dict[str, Any]] = []
    legend: list[str] = []
    for entry in drawn:
        series: Series = entry["series"]
        points: list[_Point] = entry["points"]
        if log_y:
            kept = [p for p in points if p.y > 0]
            if len(kept) != len(points):
                plot.notes.append(
                    tr(
                        "charts.2accf7c6beaf",
                        entry_name=entry["name"],
                        len_points_len_kept=len(points) - len(kept),
                    )
                )
            points = kept
        if log_x:
            kept = [p for p in points if p.x > 0]
            if len(kept) != len(points):
                plot.notes.append(
                    tr(
                        "charts.9a13fd186784",
                        entry_name=entry["name"],
                        len_points_len_kept=len(points) - len(kept),
                    )
                )
            points = kept
        labels = (
            _labels(series, points, entry["unit"], None)
            if chart.elements.labels
            else {}
        )
        data = []
        for index, point in enumerate(points):
            position = categories.index(point.x) if kind == "category" else point.x
            value = [point.y, position] if horizontal else [position, point.y]
            item: dict[str, Any] = {"value": value}
            if index in labels:
                item["label"] = labels[index]
            data.append(item)
            span = point.span or _supplied_span(
                series.uncertainty, point, analysis, point.y
            )
            plot.table.append(
                {
                    "series": entry["name"],
                    "x": point.raw_x,
                    "y": point.y,
                    "lower": span.lower if span and span.ok else None,
                    "upper": span.upper if span and span.ok else None,
                    "n": point.n,
                    "key": point.key,
                    "label": labels.get(index, {}).get("formatter", ""),
                }
            )
            plot.lineage.append(
                {
                    "series_id": f"{series.id}:{entry['name']}",
                    "data_index": index,
                    "field": field_name(series.y, analysis),
                    "operation": "mean"
                    if series.uncertainty.kind in ("sd", "sem", "ci")
                    else (
                        ("sum" if series.aggregate == "none" else series.aggregate)
                        if entry["grouped"]
                        else "value"
                    ),
                    "indexes": point.indexes,
                }
            )
        option: dict[str, Any] = {
            "id": f"{series.id}:{entry['name']}",
            "name": entry["name"],
            "type": {"column": "bar", "bar": "bar"}.get(chart.type, chart.type),
            "data": data,
            "labelLayout": {"hideOverlap": True, "moveOverlap": "shiftY"},
            "emphasis": {"focus": "series"},
        }
        if chart.type == "line":
            option["showSymbol"] = len(points) <= 200
        series_options.append(option)
        legend.append(entry["name"])

        # -- uncertainty ----------------------------------------------------
        if series.uncertainty.kind != "none" and chart.elements.error_bars:
            spans, missing, reasons = [], 0, set()
            for point in points:
                span = point.span or _supplied_span(
                    series.uncertainty, point, analysis, point.y
                )
                position = categories.index(point.x) if kind == "category" else point.x
                if span is not None and span.ok:
                    spans.append([position, span.lower, span.upper])
                else:
                    missing += 1
                    reasons.add((span.reason if span else "") or point.span_note)
            method = METHOD_LABELS.get(series.uncertainty.kind, "")
            if series.uncertainty.kind == "ci":
                method = f"{series.uncertainty.level:.0%} {method}"
            if series.uncertainty.kind in ("fixed", "percent"):
                method += f" ({series.uncertainty.amount:g}{'%' if series.uncertainty.kind == 'percent' else ' ' + entry['unit']})".rstrip()
            band = series.uncertainty.band and chart.type == "line" and not horizontal
            if spans and band:
                series_options += [
                    {
                        "name": tr("charts.e8156bdc54b2", entry_name=entry["name"]),
                        "type": "line",
                        "data": [[p, lo] for p, lo, _hi in spans],
                        "stack": tr("charts.3815abb8e104", option_id=option["id"]),
                        "symbol": "none",
                        "lineStyle": {"opacity": 0},
                        "silent": True,
                        "tooltip": {"show": False},
                    },
                    {
                        "name": tr("charts.e8156bdc54b2", entry_name=entry["name"]),
                        "type": "line",
                        "data": [[p, hi - lo] for p, lo, hi in spans],
                        "stack": tr("charts.3815abb8e104", option_id=option["id"]),
                        "symbol": "none",
                        "lineStyle": {"opacity": 0},
                        "areaStyle": {"opacity": 0.2},
                        "silent": True,
                        "tooltip": {"show": False},
                    },
                ]
            elif spans:
                series_options.append(
                    {
                        "name": f"{entry['name']} {method}",
                        "type": "custom",
                        ":renderItem": _ERROR_BAR_JS
                        % ("false" if horizontal else "true"),
                        "data": spans,
                        "encode": {"x": [1, 2], "y": 0}
                        if horizontal
                        else {"x": 0, "y": [1, 2]},
                        "z": 5,
                        "silent": True,
                        "tooltip": {"show": False},
                    }
                )
            plot.notes.append(
                tr("charts.c7789576bcae", entry_name=entry["name"], method=method)
            )
            if missing:
                why = "; ".join(sorted(r for r in reasons if r)) or "not available"
                plot.notes.append(
                    tr(
                        "charts.fdea134ea392",
                        entry_name=entry["name"],
                        missing=missing,
                        why=why,
                    )
                )

        # -- X uncertainty (scatter) ----------------------------------------
        if (
            chart.type == "scatter"
            and chart.x_uncertainty.kind not in ("none", "sd", "sem", "ci")
            and chart.elements.error_bars
        ):
            spans = []
            for point in points:
                span = _supplied_span(chart.x_uncertainty, point, analysis, point.x)
                if span is not None and span.ok:
                    spans.append([point.y, span.lower, span.upper])
            if spans:
                series_options.append(
                    {
                        "name": tr("charts.38b2e30e4cce", entry_name=entry["name"]),
                        "type": "custom",
                        ":renderItem": _ERROR_BAR_JS % "false",
                        "data": spans,
                        "encode": {"x": [1, 2], "y": 0},
                        "z": 5,
                        "silent": True,
                        "tooltip": {"show": False},
                    }
                )
                plot.notes.append(
                    tr(
                        "charts.d0602185d4a7",
                        entry_name=entry["name"],
                        METHOD_LABELS_get_chart_x_uncertainty_ki=METHOD_LABELS.get(
                            chart.x_uncertainty.kind, ""
                        ),
                    )
                )

        # -- trend ------------------------------------------------------------
        if series.trend.kind != "none" and chart.elements.trend:
            observed = (
                "grouped observations" if entry["grouped"] else "raw observations"
            )
            if kind == "category" and series.trend.kind != "moving_average":
                plot.notes.append(tr("charts.1766b5a2772c", entry_name=entry["name"]))
            elif horizontal:
                plot.notes.append(tr("charts.edd47899e774", entry_name=entry["name"]))
            else:
                origin = 0.0
                scale = 1.0
                unit_note = ""
                if kind == "time" and points:
                    origin, scale = (
                        points[0].x,
                        86_400_000.0,
                    )  # days since the first point
                    first = datetime.fromtimestamp(origin / 1000)
                    unit_note = tr("charts.0e6136608770", first=first)
                pairs = [
                    (
                        (categories.index(p.x) + 1)
                        if kind == "category"
                        else (p.x - origin) / scale,
                        p.y,
                    )
                    for p in points
                ]
                result = fit(
                    series.trend.kind,
                    pairs,
                    degree=series.trend.degree,
                    period=series.trend.period,
                )
                caption = result.caption(
                    series.trend.show_equation, series.trend.show_r2
                )
                plot.notes.append(
                    tr(
                        "charts.b236886324a3",
                        entry_name=entry["name"],
                        observed=observed,
                        caption=caption,
                        unit_note=unit_note,
                    )
                )
                if result.ok:
                    series_options.append(
                        {
                            "name": tr("charts.010dbac29120", entry_name=entry["name"]),
                            "type": "line",
                            "data": [
                                [
                                    (round(x) - 1)
                                    if kind == "category"
                                    else x * scale + origin,
                                    y,
                                ]
                                for x, y in result.points
                            ],
                            "symbol": "none",
                            "smooth": False,
                            "lineStyle": {"type": "dashed", "width": 2},
                            "silent": True,
                        }
                    )
                    legend.append(tr("charts.010dbac29120", entry_name=entry["name"]))

    # With one series its field names the value axis; several share only a unit.
    single = len(chart.series) == 1
    y_title = _axis_title(
        chart.y_axis.title,
        y_unit or (drawn[0]["unit"] if single else ""),
        (field_name(chart.series[0].y, analysis) or "") if single else "",
    )
    value_axis = {
        "type": "log" if log_y else "value",
        "name": y_title if chart.y_axis.show_title else "",
        "nameLocation": "middle",
        "nameGap": 46,
        "scale": chart.type in ("scatter", "line"),
        "splitLine": {"show": chart.elements.gridlines},
    }
    x_title = (
        _axis_title(chart.x_axis.title, chart.x_axis.unit, x_name or "")
        if chart.x_axis.show_title
        else ""
    )
    if kind == "category":
        position_axis: dict[str, Any] = {"type": "category", "data": categories}
    elif kind == "time":
        position_axis = {"type": "time"}
    else:
        position_axis = {"type": "log" if log_x else "value", "scale": True}
    position_axis |= {
        "name": x_title,
        "nameLocation": "middle",
        "nameGap": 30,
        "splitLine": {"show": chart.elements.gridlines and kind != "category"},
    }
    plot.option = {
        "title": {
            "text": chart.title or analysis.name,
            "show": chart.elements.title,
            "left": "center",
        },
        "tooltip": {"trigger": "item" if chart.type == "scatter" else "axis"},
        "legend": {
            "show": chart.elements.legend,
            "top": "bottom",
            "data": legend,
            "type": "scroll",
        },
        "grid": {
            "left": 70,
            "right": 30,
            "top": 50,
            "bottom": 80,
            "containLabel": False,
        },
        "toolbox": {"feature": {"saveAsImage": {"title": "Save as image"}}},
        "xAxis": value_axis if horizontal else position_axis,
        "yAxis": position_axis if horizontal else value_axis,
        "series": series_options,
        "animationDuration": 200,
    }
    if chart.type in ("line", "scatter") and kind != "category":
        plot.option["dataZoom"] = [
            {"type": "inside"},
            {"type": "slider", "bottom": 28, "height": 18},
        ]
    return plot


def _pie(chart: Chart, drawn: list[dict[str, Any]], plot: Plot) -> Plot:
    """A pie shows one non-negative series with a positive total."""
    plot.pie_choices = [(e["series"].id, e["name"]) for e in drawn]
    entry = next((e for e in drawn if e["series"].id == chart.pie_series), drawn[0])
    if len(drawn) > 1:
        plot.notes.append(tr("charts.735e5b0d237a", entry_name=entry["name"]))
    points: list[_Point] = entry["points"]
    negative = [p for p in points if p.y < 0]
    if negative:
        plot.empty_reason = tr(
            "charts.aa7f3170c6b8", len_negative=len(negative), entry_name=entry["name"]
        )
        return plot
    total = sum(p.y for p in points)
    if total <= 0:
        plot.empty_reason = tr("charts.ba1de2db63b0", entry_name=entry["name"])
        return plot
    labels = (
        _labels(entry["series"], points, entry["unit"], total)
        if chart.elements.labels
        else {}
    )
    data = []
    for index, point in enumerate(points):
        item: dict[str, Any] = {"name": str(point.x), "value": point.y}
        if index in labels:
            item["label"] = labels[index]
        data.append(item)
        plot.table.append(
            {
                "series": entry["name"],
                "x": point.raw_x,
                "y": point.y,
                "share": point.y / total,
                "n": point.n,
                "key": point.key,
                "label": labels.get(index, {}).get("formatter", ""),
            }
        )
        series = entry["series"]
        plot.lineage.append(
            {
                "series_id": series.id,
                "data_index": index,
                "field": series.y.ref,
                "operation": series.aggregate if series.aggregate != "none" else "sum",
                "indexes": point.indexes,
            }
        )
    plot.option = {
        "title": {
            "text": chart.title,
            "show": chart.elements.title and bool(chart.title),
            "left": "center",
        },
        "tooltip": {"trigger": "item", "formatter": "{b}: {c} ({d}%)"},
        "legend": {"show": chart.elements.legend, "top": "bottom", "type": "scroll"},
        "toolbox": {"feature": {"saveAsImage": {"title": "Save as image"}}},
        "series": [
            {
                "id": entry["series"].id,
                "name": entry["name"],
                "type": "pie",
                "radius": "62%",
                "data": data,
                "label": {"show": False},
            }
        ],
    }
    return plot


def _histogram(revision: Revision, analysis: AnalysisSpec, plot: Plot) -> Plot:
    """Equal-width bins of one numeric field; counts add up to the valid inputs."""
    chart = analysis.chart
    series = chart.series[0]
    name = field_name(series.y, analysis)
    cells = [row.get(name) for row in revision.rows]
    invalid = revision.invalid.get(name or "", {})
    values = [
        float(n)
        for i, n in ((i, to_number(c)) for i, c in enumerate(cells))
        if n is not None and i not in invalid and not isinstance(cells[i], str)
    ]
    skipped = len(cells) - len(values)
    if not values:
        plot.empty_reason = tr("charts.c09a3c144c3f", name=name)
        return plot
    low, high = min(values), max(values)
    bins = max(1, chart.bins) if high > low else 1
    width = (high - low) / bins if high > low else 1.0
    counts = [0] * bins
    for value in values:
        counts[min(int((value - low) / width), bins - 1) if high > low else 0] += 1
    unit = chart.x_axis.unit or revision.units.get(name or "", "")
    labels = []
    for index, count in enumerate(counts):
        start, end = low + index * width, low + (index + 1) * width
        closing = "]" if index == bins - 1 else ")"
        labels.append(f"[{start:.6g}, {end:.6g}{closing}")
        plot.table.append(
            {
                "series": name,
                "bin": labels[-1],
                "lower": start,
                "upper": end,
                "count": count,
            }
        )
        indexes = tuple(
            i
            for i, c in enumerate(cells)
            if to_number(c) is not None
            and i not in invalid
            and not isinstance(c, str)
            and (
                min(int((float(to_number(c)) - low) / width), bins - 1)
                if high > low
                else 0
            )
            == index
        )
        plot.lineage.append(
            {
                "series_id": series.id,
                "data_index": index,
                "field": name,
                "operation": "count",
                "indexes": indexes,
            }
        )
    plot.notes.append(
        tr("charts.6150fce78157", len_values=len(values), bins=bins, width=width)
        + (f" {unit}" if unit else "")
        + "; the last bin includes its upper bound."
    )
    if skipped:
        plot.notes.append(tr("charts.c0a80a979d3d", skipped=skipped))
    plot.option = {
        "title": {
            "text": chart.title or analysis.name,
            "show": chart.elements.title,
            "left": "center",
        },
        "tooltip": {"trigger": "axis"},
        "toolbox": {"feature": {"saveAsImage": {"title": "Save as image"}}},
        "grid": {"left": 70, "right": 30, "top": 50, "bottom": 90},
        "xAxis": {
            "type": "category",
            "data": labels,
            "name": _axis_title(chart.x_axis.title, unit, name or ""),
            "nameLocation": "middle",
            "nameGap": 50,
            "axisLabel": {"rotate": 30},
        },
        "yAxis": {
            "type": "value",
            "name": "count",
            "minInterval": 1,
            "splitLine": {"show": chart.elements.gridlines},
        },
        "series": [
            {
                "id": series.id,
                "name": tr("charts.148f8da407df", name=name),
                "type": "bar",
                "barCategoryGap": "2%",
                "data": counts,
                "label": {
                    "show": chart.elements.labels and series.labels.mode != "none",
                    "position": "top",
                },
            }
        ],
    }
    return plot


def build_plot(
    revision: Revision,
    analysis: AnalysisSpec,
    *,
    source: str = "",
    parameters: dict[str, Any] | None = None,
    view=None,
    expressions=None,
) -> Plot:
    """Draw and describe a single immutable revision, including row lineage."""
    plot = _build_plot(revision, analysis)
    plot.option.pop("toolbox", None)  # app image exports include the frozen context
    for point_index, point in enumerate(plot.lineage):
        series = next(
            (
                s
                for s in plot.option.get("series", [])
                if s.get("id") == point["series_id"]
            ),
            None,
        )
        if series is not None:
            data = series["data"]
            index = point["data_index"]
            if not isinstance(data[index], dict):
                data[index] = {"value": data[index]}
            data[index].update(dbvGeneration=revision.generation, dbvPoint=point_index)
    chart = analysis.chart
    formulas = {f.name: f for f in analysis.formulas}
    for point in plot.lineage:
        # Pie formula refs carry ids; resolve to the actual output column.
        formula = analysis.formula_by_id(point["field"] or "")
        if formula:
            point["field"] = formula.name
    included = {
        i
        for point in plot.lineage
        for i in point["indexes"]
        if (
            to_number(revision.rows[i].get(point["field"])) is not None
            or (
                point["operation"] == "count"
                and revision.rows[i].get(point["field"]) is not None
            )
        )
        and i not in revision.invalid.get(point["field"], {})
    }
    plot.context = [
        tr("charts.e7f0c937d48e", source_or_result=source or "result"),
        revision.describe(),
        tr(
            "charts.be25a4f76a19",
            len_included=len(included),
            revision_count=revision.count,
        ),
        tr(
            "charts.a04ec05740dc",
            field_name_chart_x_analysis_or_row_posit=field_name(chart.x, analysis)
            or "row position",
        ),
    ]
    if parameters:
        plot.context.append(
            tr("ui.e712b794ffed") + ", ".join(f"{k}={v}" for k, v in parameters.items())
        )
    if view:
        if view.search:
            plot.context.append(tr("charts.2e4fb23ff51d", view_search=view.search))
        if view.column_filters:
            plot.context.append(
                tr("ui.22b394894c75")
                + json.dumps(view.column_filters, default=str, ensure_ascii=False)
            )
    if chart.split_by:
        plot.context.append(
            tr(
                "charts.682bb900a942",
                field_name_chart_split_by_analysis=field_name(chart.split_by, analysis),
            )
        )
    for series in chart.series:
        name = field_name(series.y, analysis) or "unknown"
        operations = {
            p["operation"]
            for p in plot.lineage
            if p["series_id"].split(":")[0] == series.id
        }
        operation = next(iter(operations), series.aggregate)
        unit = chart.y_axis.unit or revision.units.get(name, "")
        formula = formulas.get(name)
        expression = f" = {formula.expression}" if formula else ""
        if not expression and expressions and name in expressions:
            expression = f" = {expressions[name]}"
        plot.context.append(
            tr(
                "charts.b1232f4db906",
                series_name_or_name=series.name or name,
                operation=operation,
                name=name,
                expression=expression,
            )
            + (f" [{unit}]" if unit else "")
            + (
                tr(
                    "charts.2b99f4b5b517",
                    field_name_chart_x_analysis=field_name(chart.x, analysis),
                )
                if operation not in ("none", "value")
                else ""
            )
        )
        contributors = {
            i
            for point in plot.lineage
            if point["series_id"].split(":")[0] == series.id
            for i in point["indexes"]
            if i in included
        }
        plot.context.append(
            tr(
                "charts.1a038b23ffa1",
                series_name_or_name=series.name or name,
                len_contributors=len(contributors),
                revision_count_len_contributors=revision.count - len(contributors),
            )
        )
        if unit == "%" and formula:
            import ast

            try:
                expression_tree = ast.parse(formula.expression, mode="eval")
                denominator = next(
                    (
                        ast.unparse(node.right)
                        for node in ast.walk(expression_tree)
                        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div)
                    ),
                    None,
                )
            except SyntaxError:
                denominator = None
            plot.context.append(
                tr(
                    "charts.78244f811ecc",
                    denominator_or_formula_expression=denominator or formula.expression,
                )
            )
    excluded = [i for i in range(revision.count) if i not in included]
    if excluded:
        plot.context.append(
            tr("charts.dd7da5559b83", len_excluded=len(excluded))
            + "; ".join(
                f"{revision.keys[i] or 'row ' + str(i + 1)}: "
                + ", ".join(f"{k}={v}" for k, v in revision.rows[i].items())
                for i in excluded[:3]
            )
        )
    if chart.type == "pie" and plot.table:
        total = sum(row["y"] for row in plot.table)
        plot.context.append(
            tr(
                "charts.7446de9390a2",
                total=total,
                chart_y_axis_unit_or_next_iter_revision_=chart.y_axis.unit
                or next(iter(revision.units.values()), ""),
            )
        )
    plot.context.extend(plot.notes)
    return plot
