"""Restricted, loopback-only Runtime. No Designer pages or REST router are registered."""

from __future__ import annotations

from nicegui import run, ui

from dbvisual.app.form_service import (
    check_submit_rules,
    evaluate_form_rules,
    save_record,
    validate_record,
)
from dbvisual.app.packages import authorize, verify_schema
from dbvisual.app.report_service import ReportSpec, load_report
from dbvisual.app.rls import identity_changed, open_identity
from dbvisual.app.sheet_service import build_view, column_types, resolve_saved_engine
from dbvisual.core.introspect import resolve_table
from dbvisual.i18n import t
from dbvisual.meta import objects


def read(state, aid, key):
    row, model, c = authorize(state.store, aid, key, "view")
    who, params = open_identity(c, getattr(model, "rls", False))
    engine, meta = resolve_saved_engine(
        c, state.secrets, session_settings=params, refresh=True
    )
    verify_schema(state.store, aid, key, model, meta)
    report = (
        model
        if row["kind"] == "report"
        else ReportSpec(
            connection_id=c["id"],
            spec=model.master_spec if row["kind"] == "master_detail" else model.spec,
        )
    )
    defaults = {p.name: p.default for p in (report.params or report.spec.params)}
    rows = load_report(engine, meta, report, defaults, limit=5000)
    return row, model, c, who, engine, meta, rows


def _current_binding(state, aid, key, binding, action):
    row, model, c = authorize(state.store, aid, key, action)
    old, who, specification = binding
    if old != c or row["queryspec_json"] != specification or identity_changed(
        c, getattr(model, "rls", False), who
    ):
        raise PermissionError("identity")
    return model, c


def update(state, aid, key, binding, original, changes):
    model, c = _current_binding(state, aid, key, binding, "edit")
    _, params = open_identity(c, model.rls)
    engine, meta = resolve_saved_engine(
        c, state.secrets, session_settings=params, refresh=True
    )
    verify_schema(state.store, aid, key, model, meta)
    table = resolve_table(meta, model.spec.main_table)
    view = build_view(model.spec, meta)
    rules = evaluate_form_rules(model.form_rules, original)
    fields = {
        f.field
        for f in model.fields
        if not f.read_only and not any(rules.get(f.field, {}).values())
    }
    if set(changes) - fields.intersection(view.writable_fields()) or not view.pk_fields:
        raise PermissionError("fields")
    record = {**original, **changes}
    if validate_record(model.fields, record) or check_submit_rules(
        model.submit_rules, record
    ):
        raise ValueError("validation")
    save_record(
        engine,
        view,
        table,
        record,
        is_new=False,
        original=original,
        before_commit=lambda *_: _current_binding(state, aid, key, binding, "edit"),
    )


async def render(state, aid):
    from dbvisual.app.components.chart_details import data_table
    from dbvisual.app.components.form_canvas import ResultForm, render_fields

    config = next(iter(objects.items(state.store, aid, "runtime").values()))
    menu = {
        key: authorize(state.store, aid, key, "view")[0]["name"]
        for key in config["menu"]
    }
    area = None
    revision = 0
    active = None

    async def open_item(key):
        nonlocal active, revision
        revision += 1
        token = revision
        if active:
            active.close()
        area.clear()
        try:
            row, model, c = authorize(state.store, aid, key, "view")
            if row["kind"] == "form" and model.mode == "results":

                def preflight():
                    _, params = open_identity(c, model.rls)
                    _, meta = resolve_saved_engine(
                        c, state.secrets, session_settings=params, refresh=True
                    )
                    verify_schema(state.store, aid, key, model, meta)

                await run.io_bound(preflight)
                if revision != token:
                    return
                with area:
                    active = ResultForm(model, state)
                    await active.refresh()
                return
            row, model, c, who, engine, meta, data = await run.io_bound(
                read, state, aid, key
            )
            if revision != token:
                return
            with area:
                ui.label(row["name"]).classes("text-2xl")
                if data.truncated:
                    ui.label(t("designer.partial")).classes("text-warning")
                if row["kind"] != "form" or not data.rows:
                    data_table(data.rows, columns=data.fields)
                    if row["kind"] == "master_detail" and data.rows:
                        field = (
                            model.master_pk_field
                            or build_view(model.master_spec, meta).pk_fields[0]
                        )
                        detail_box = ui.column().classes("w-full")

                        request = 0

                        def fetch_details(value):
                            binding = (c, who, row["queryspec_json"])
                            _current_binding(state, aid, key, binding, "view")
                            found = []
                            for d in model.details:
                                report = ReportSpec(connection_id=c["id"], spec=d.spec)
                                detail = load_report(
                                    engine, meta, report, {d.param_name: value}, limit=1000
                                )
                                found.append((d.title, detail))
                            _current_binding(state, aid, key, binding, "view")
                            return found

                        async def details(e):
                            nonlocal request
                            request += 1
                            selected = request
                            detail_box.clear()
                            try:
                                found = await run.io_bound(fetch_details, e.value)
                            except Exception:
                                if revision == token and request == selected:
                                    ui.notify(t("rc.fail"), type="negative")
                                return
                            if revision != token or request != selected:
                                return
                            with detail_box:
                                for title, detail in found:
                                    ui.label(title)
                                    if detail.truncated:
                                        ui.label(t("designer.partial")).classes("text-warning")
                                    data_table(detail.rows, columns=detail.fields)

                        ui.select(
                            [r[field] for r in data.rows],
                            label=field,
                            on_change=details,
                        )
                    return
                view = build_view(model.spec, meta)
                writable = bool(
                    "edit" in config["actions"]
                    and view.pk_fields
                    and not c.get("read_only")
                )
                detail = ui.column().classes("w-full")

                def select(idx):
                    detail.clear()
                    record = data.rows[idx]
                    with detail:
                        fields, _ = render_fields(
                            model,
                            record,
                            view,
                            column_types(meta, view),
                            preview=not writable,
                        )

                        async def save():
                            try:
                                if token != revision:
                                    return
                                changes = {
                                    k: f.value
                                    for k, f in fields.items()
                                    if f.editable and f.value != record.get(k)
                                }
                                if not changes:
                                    return
                                if any(f.validate() for f in fields.values()):
                                    return
                                await run.io_bound(
                                    update, state, aid, key,
                                    (c, who, row["queryspec_json"]), record, changes
                                )
                                if token == revision:
                                    await open_item(key)
                            except Exception:
                                ui.notify(t("rc.fail"), type="negative")

                        if writable:
                            ui.button(
                                t("common.save"), icon="save", on_click=save
                            ).props("no-caps data-testid=runtime-save")

                ui.select(
                    {
                        i: " · ".join(str(r[k]) for k in view.pk_fields) or str(i + 1)
                        for i, r in enumerate(data.rows)
                    },
                    label=t("m.key"),
                    value=0,
                    on_change=lambda e: select(e.value),
                ).classes("w-64")
                select(0)
        except Exception:
            if token == revision:
                with area:
                    ui.label(t("rc.fail")).classes("text-negative")

    with ui.row().classes("items-center w-full"):
        ui.icon(config["icon"]).classes("text-3xl")
        ui.label(
            next(a["name"] for a in state.store.list_applications() if a["id"] == aid)
        ).classes("text-xl")
        ui.select(
            menu, value=config["start"], on_change=lambda e: open_item(e.value)
        ).classes("w-64")
    area = ui.column().classes("w-full")
    await open_item(config["start"])


def launch(aid, port=None, desktop=False):
    from dbvisual.app.state import init_state

    state = init_state()
    if not objects.items(state.store, aid, "runtime"):
        raise ValueError("application")

    @ui.page("/")
    async def start():
        from dbvisual import i18n

        language = next(iter(objects.items(state.store, aid, "runtime").values()))[
            "language"
        ]
        i18n._language.set(language)
        await render(state, aid)

    ui.run(
        host="127.0.0.1",
        port=port,
        title="DBVisual Runtime",
        native=desktop,
        reload=False,
        show=False,
    )
