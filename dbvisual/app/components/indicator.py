"""Visual controls shared by dashboard design and preview."""

from nicegui import ui

from dbvisual.app.indicators import Indicator
from dbvisual.i18n import t as tr


def indicator_dialog(element, fields, on_apply):
    from pydantic import ValidationError

    settings = element.indicator or Indicator()
    bands = []

    def add_band(b=None):
        with band_box, ui.row().classes("items-center gap-2 w-full") as row:
            title = ui.input(tr("designer.label"), value=b.name if b else "").classes(
                "w-28"
            )
            start = ui.input(
                tr("form_layout.minimum_5d398e"), value=str(b.lower) if b else ""
            ).classes("w-20")
            left = ui.checkbox("≥", value=b.include_lower if b else True)
            end = ui.input(
                tr("form_layout.maximum_a8df2f"), value=str(b.upper) if b else ""
            ).classes("w-20")
            right = ui.checkbox("≤", value=b.include_upper if b else False)
            color = ui.select(
                {
                    "green": "🟢",
                    "orange": "🟠",
                    "red": "🔴",
                    "blue": "🔵",
                    "purple": "🟣",
                },
                value=b.color if b else "green",
            )
            items = dict(
                name=title,
                lower=start,
                upper=end,
                include_lower=left,
                include_upper=right,
                color=color,
            )
            bands.append(items)

            def remove():
                bands.remove(items)
                row.delete()

            ui.button(icon="delete", on_click=remove).props("flat dense").tooltip(
                tr("designer.remove")
            )

    def accept():
        try:
            indicator = Indicator(
                display=style.value,
                precision=int(places.value),
                unit=unit.value,
                lower=lower.value,
                upper=upper.value,
                reference=target.value.strip() or None,
                period=period.value or "",
                previous=previous.value, comparison=mode.value, by=by.value or "",
                reference_from=start_month.value, reference_to=end_month.value,
                negative=negative.value,
                bands=[{k: v.value for k, v in row.items()} for row in bands],
            )
        except (ValidationError, TypeError, ValueError) as exc:
            text = str(tr("workspace.bounds"))
            if str(tr("workspace.overlap")) in str(exc):
                text = str(tr("workspace.overlap"))
            error.set_text(text)
            return
        on_apply(indicator)
        dialog.close()

    with ui.dialog() as dialog, ui.card().classes("w-[780px] max-w-full gap-3"):
        ui.label(tr("workspace.indicator")).classes("text-lg font-semibold")
        with ui.row().classes("w-full items-center"):
            style = ui.select(
                {
                    k: tr("workspace." + k)
                    for k in ("kpi", "gauge", "progress", "trend")
                },
                value=settings.display,
                label=tr("workspace.indicator"),
            ).classes("w-48")
            unit = ui.input(tr("workspace.unit"), value=settings.unit).classes("w-28")
            places = ui.number(
                tr("workspace.precision"),
                value=settings.precision,
                min=0,
                max=12,
                precision=0,
            ).classes("w-28")
        with ui.row():
            lower = ui.input(
                tr("form_layout.minimum_5d398e"), value=str(settings.lower)
            )
            upper = ui.input(
                tr("form_layout.maximum_a8df2f"), value=str(settings.upper)
            )
            target = ui.input(
                tr("workspace.target"),
                value=str(settings.reference) if settings.reference is not None else "",
            )
        with ui.row().classes("items-center"):
            choices = list(
                dict.fromkeys(
                    [*fields, *([settings.period] if settings.period else [])]
                )
            )
            period = ui.select(
                choices,
                value=settings.period or None,
                label=tr("workspace.period"),
                clearable=True,
            ).classes("w-52")
            previous = ui.checkbox(
                tr("workspace.compare_period"),
                value=settings.previous,
                on_change=lambda e: target.set_enabled(not e.value),
            )
            target.set_enabled(not settings.previous)
        mode = ui.select({k: tr("dash."+k) for k in ("legacy", "available", "calendar", "year", "range")},
                         value=settings.comparison, label=tr("workspace.compare_period")).classes("w-full")
        with ui.row().classes("w-full"):
            start_month = ui.input(tr("dash.from"), value=settings.reference_from)
            end_month = ui.input(tr("dash.to"), value=settings.reference_to)
        for widget in (start_month, end_month):
            widget.bind_visibility_from(mode, "value", backward=lambda m: m=="range")
        by = ui.select(list(dict.fromkeys([*fields, *([settings.by] if settings.by else [])])),
                       label=tr("dash.by"), clearable=True, value=settings.by or None).classes("w-full")
        negative = ui.select(
            {
                k: tr("workspace." + ("no_value" if k == "unavailable" else k))
                for k in ("unavailable", "absolute", "signed")
            },
            value=settings.negative,
            label=tr("workspace.negative"),
        ).classes("w-full")
        band_box = ui.column().classes("w-full gap-1")
        for b in settings.bands:
            add_band(b)
        ui.button(
            tr("workspace.add_range"), icon="add", on_click=lambda: add_band()
        ).props("flat")
        error = ui.label().props("role=alert").classes("text-negative")
        with ui.row():
            ui.button(tr("common.save"), on_click=accept)
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
    dialog.open()


def render_indicator(result, on_details):
    config, reading = result.element.indicator, result.reading
    value = reading.value
    if value is None:
        ui.label(tr("workspace.no_data"))
        return
    color = reading.band.color if reading.band else "blue"
    fraction = max(
        0.0, min(1.0, float((value - config.lower) / (config.upper - config.lower)))
    )
    if config.display == "progress":
        ui.linear_progress(value=fraction, color=color, show_value=False).props(
            "rounded size=12px"
        )
    elif config.display == "gauge":
        ui.echart(
            {
                "series": [
                    {
                        "type": "gauge",
                        "min": float(config.lower),
                        "max": float(config.upper),
                        "axisLine": {
                            "lineStyle": {"width": 9, "color": _colors(config)}
                        },
                        "axisTick": {"show": False},
                        "axisLabel": {"show": False},
                        "splitLine": {"length": 6},
                        "pointer": {"width": 4},
                        "detail": {"show": False},
                        "data": [{"value": float(value)}],
                    }
                ]
            }
        ).classes("w-full h-32").on("click", on_details)
    elif config.display == "trend" and reading.points:
        ui.echart(
            {
                "grid": {"top": 6, "bottom": 8, "left": 8, "right": 8},
                "xAxis": {
                    "type": "category",
                    "show": False,
                    "data": [p[0] for p in reading.points],
                },
                "yAxis": {"type": "value", "show": False, "scale": True},
                "series": [
                    {
                        "type": "line",
                        "symbol": "circle",
                        "data": [
                            float(y) if y is not None else None
                            for _, y in reading.points
                        ],
                    }
                ],
            }
        ).classes("w-full h-20").on("click", on_details)
    if reading.band:
        ui.badge(reading.band.name, color=color)
    if reading.reference is not None:
        ui.label(
            f"{tr('workspace.target')} {config.format(reading.reference)} · Δ {config.format(reading.delta)}"
        )
    if reading.percent is not None:
        ui.label(f"{reading.percent:+.{config.precision}f}%").classes("font-semibold")
    elif reading.reason and (reading.reason != "no_reference" or config.previous):
        ui.label(tr("workspace." + reading.reason)).classes("text-xs")


def _colors(config):
    colors = []
    start = config.lower
    for b in sorted(config.bands, key=lambda band: band.lower):
        if b.lower > start:
            colors.append(
                [
                    float((b.lower - config.lower) / (config.upper - config.lower)),
                    "#94a3b8",
                ]
            )
        colors.append(
            [float((b.upper - config.lower) / (config.upper - config.lower)), b.color]
        )
        start = b.upper
    if start < config.upper:
        colors.append([1, "#94a3b8"])
    return colors
