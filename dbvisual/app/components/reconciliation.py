"""Choose saved sources, map columns and review individual corrections."""

from __future__ import annotations

import json
from pathlib import Path

from nicegui import run, ui

from dbvisual.app import reconcile as rc
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.core.rowstream import CancelToken
from dbvisual.i18n import t
from dbvisual.meta import objects


def button():
    ui.button(t("rc.title"), icon="compare_arrows", on_click=dialog).props(
        "outline no-caps data-testid=compare-open"
    )


def read_source(state, config, token):
    key, table = config
    if key == "snapshot":
        number = int(table.get("block", 1)) if isinstance(table, dict) else 1
        path = Path(table["path"] if isinstance(table, dict) else table)
        if path.stat().st_size > 16000000:
            raise ValueError("size")
        with path.open("rb") as stream:
            data = json.loads(stream.read(16000001))
        if data.get("stale"):
            raise ValueError("revision")
        if not 1 <= number <= len(data["blocks"]):
            raise ValueError("block")
        block = data["blocks"][number - 1]
        rows = block["rows"]
        return rc.Source(
            f"{path.name} · #{number} · {block.get('source', '')} · {objects.digest([str(path.resolve()), data.get('refreshed')])}",
            dict.fromkeys(block["columns"]),
            [],
            rows[:25000],
            bool(block.get("partial") or len(rows) > 25000),
            filters=block["filters"],
        )
    kind, key = key.split("/")
    if kind == "publication":
        from dbvisual.app.publications import OutputRef, resolve

        ref = OutputRef.model_validate(table["ref"])
        if ref.output_id != key or ref.kind != "table":
            raise ValueError("revision")
        data = resolve(ref, table["cid"], limit=25000, cancel=token, state=state)
        return rc.Source(
            f"Notebook · {table['label']} · {key}",
            ref.fields,
            [],
            list(data.rows),
            data.truncated,
        )
    if kind == "report":
        from dbvisual.app.notebook_runtime import open_saved_source

        source = open_saved_source(state, {"kind": "report", "definition_id": int(key)})
        data = source.load(token)
        return rc.Source(
            source.title + " · " + key,
            dict.fromkeys(data.fields),
            list(source.key_fields or []),
            list(data.rows[:25000]),
            data.truncated or len(data.rows) > 25000,
        )
    if kind != "db":
        raise ValueError("source")
    c = state.store.get_connection(int(key))
    engine, meta = resolve_saved_engine(c, state.secrets, refresh=True)
    return rc.read(
        engine,
        meta.tables[table],
        label=c["name"] + " · " + str(c["resource_id"]),
        writable=not c.get("read_only"),
        cancel=token,
    )


async def dialog():
    state = get_state()
    store = state.store
    sources = {"db/" + str(c["id"]): c["name"] for c in store.list_connections()}
    sources.update(
        {
            "report/" + str(d["id"]): d["name"]
            for d in store.list_definitions()
            if d["kind"] == "report"
        }
    )
    from dbvisual.app.publications import table_outputs

    publications = {
        "publication/" + ref.output_id: dict(
            label=label, cid=cid, ref=ref.model_dump(mode="json")
        )
        for label, cid, ref in await run.io_bound(lambda: list(table_outputs(state)))
    }
    sources.update(
        {key: "Notebook · " + obj["label"] for key, obj in publications.items()}
    )
    sources["snapshot"] = t("rc.snapshot")
    saved = {
        k: x
        for a in store.list_applications()
        for k, x in objects.items(store, a["id"], "comparison").items()
    }
    token = CancelToken()
    serial = 0
    inputs = []
    draft = []

    def invalidate():
        nonlocal serial
        serial += 1
        token.cancel()
        results.clear()
        corrections.clear()

    def clear():
        invalidate()
        mapping.clear()
        draft.clear()

    def problem():
        status.set_text(t("rc.fail"))

    with (
        ui.dialog().props("persistent") as dlg,
        ui.card()
        .classes("w-[1150px] max-w-[96vw] gap-2")
        .props("data-testid=compare-panel"),
    ):
        with ui.row().classes("items-center w-full"):
            ui.label(t("rc.title")).classes("text-xl font-semibold")
            app = ui.input(
                t("applications.applications_76c74b"), value="Default"
            ).props("dense")
            if saved:

                async def recall(e):
                    record = saved[e.value]
                    app.value = record["app"]
                    for (src, table, path, number), (s, name) in zip(
                        inputs, record["sources"], strict=True
                    ):
                        if s not in sources:
                            problem()
                            return
                        src.value = s
                        if s == "snapshot":
                            path.value = (
                                name.get("path") if isinstance(name, dict) else name
                            )
                            number.value = (
                                name.get("block", 1) if isinstance(name, dict) else 1
                            )
                        if (
                            s.startswith("publication/")
                            and publications[s]["ref"] != name["ref"]
                        ):
                            problem()
                            return
                        if s.startswith("db/"):
                            await tables(s, table, name)
                    await load(record)

                ui.select(
                    {k: r["app"] + " · " + k[:7] for k, r in saved.items()},
                    on_change=recall,
                    label=t("rc.title"),
                ).classes("w-64")
            ui.space()
            ui.button(t("m.error"), on_click=invalidate).props("flat")
            ui.button(icon="close", on_click=lambda: (clear(), dlg.close())).props(
                "flat round"
            )

        async def tables(value, table, name=None):
            def names():
                c = store.get_connection(int(value.split("/")[1]))
                _, md = resolve_saved_engine(c, state.secrets)
                return sorted(md.tables.keys())

            if value.startswith("db/"):
                try:
                    opts = await run.io_bound(names)
                    table.set_options(opts, value=name if name in opts else None)
                except Exception:
                    problem()

        async def changed(e, index):
            clear()
            src, table, path, number = inputs[index]
            table.set_visibility(src.value.startswith("db/"))
            path.set_visibility(src.value == "snapshot")
            number.set_visibility(src.value == "snapshot")
            table.set_options([], value=None)
            await tables(e.value, table)

        with ui.row().classes("items-center w-full"):
            for i, key in enumerate(("rc.left", "rc.right")):
                with ui.column().classes("grow"):
                    src = (
                        ui.select(
                            sources,
                            label=t(key),
                            value=next(iter(sources)),
                            with_input=True,
                            on_change=lambda e, k=i: changed(e, k),
                        )
                        .props("dense outlined")
                        .classes("w-full")
                    )
                    table = (
                        ui.select(
                            [], label=t("m.source"), on_change=clear, with_input=True
                        )
                        .props("dense outlined")
                        .classes("w-full")
                    )
                    path = (
                        ui.input(t("rc.snapshot"), on_change=clear)
                        .props("dense outlined")
                        .classes("w-full")
                    )
                    path.set_visibility(False)
                    number = (
                        ui.number(
                            label="#",
                            value=1,
                            min=1,
                            step=1,
                            precision=0,
                            on_change=clear,
                        )
                        .props("dense outlined")
                        .classes("w-24")
                    )
                    number.set_visibility(False)
                    inputs.append((src, table, path, number))
            ui.button(t("rc.map"), on_click=lambda: load()).props(
                "no-caps data-testid=compare-map"
            )
        status = ui.label().props("role=status").classes("text-sm")
        mapping = ui.column().classes("w-full gap-1")
        results = ui.column().classes("w-full")
        corrections = ui.column().classes("w-full")

        def configs():
            return [
                [
                    src.value,
                    {"path": path.value, "block": number.value}
                    if src.value == "snapshot"
                    else publications.get(src.value, table.value),
                ]
                for src, table, path, number in inputs
            ]

        async def load(saved=None):
            nonlocal token
            clear()
            ticket = serial
            token = CancelToken()
            args = configs()
            status.set_text(t("workspace.reading"))
            try:
                a, b = await run.io_bound(
                    lambda: [read_source(state, x, token) for x in args]
                )
                if ticket != serial:
                    return
                status.set_text(
                    " · ".join(
                        f"{r.identity[:40]} · {r.read_at} · {len(r.rows)} "
                        + (str(t("rc.partial")) if r.partial else "")
                        for r in (a, b)
                    )
                )
                with mapping:
                    with ui.expansion(t("rc.map"), icon="tune", value=True).classes(
                        "w-full"
                    ):
                        for field in a.columns:
                            old = next(
                                (
                                    x
                                    for x in (saved or {}).get("rules", [])
                                    if x["left"] == field
                                ),
                                {},
                            )
                            match = old.get("right", field)
                            with ui.row().classes("items-center w-full"):
                                ui.label(field).classes("w-40")
                                pick = (
                                    ui.select(
                                        list(b.columns),
                                        value=match if match in b.columns else None,
                                        clearable=True,
                                        on_change=invalidate,
                                    )
                                    .props("dense")
                                    .classes("w-44")
                                )
                                key = ui.checkbox(
                                    t("m.key"),
                                    value=old.get(
                                        "key", field in a.keys and field in b.keys
                                    ),
                                    on_change=invalidate,
                                )
                                tol = (
                                    ui.input(
                                        t("wc.abs"),
                                        value=str(old.get("absolute", 0)),
                                        on_change=invalidate,
                                    )
                                    .classes("w-40")
                                    .props("dense")
                                )
                                rel = (
                                    ui.input(
                                        t("wc.rel"),
                                        value=str(old.get("relative", 0)),
                                        on_change=invalidate,
                                    )
                                    .classes("w-40")
                                    .props("dense")
                                )
                                unit = (
                                    ui.input(
                                        t("wc.unit"),
                                        value=old.get("unit", ""),
                                        on_change=invalidate,
                                    )
                                    .classes("w-28")
                                    .props("dense")
                                )
                                factor = ui.input(
                                    t("rc.factor"), value=str(old.get("factor", 1)),
                                    on_change=invalidate,
                                ).classes("w-56").props("dense data-testid=compare-factor")
                                draft.append((field, pick, key, tol, rel, unit, factor))
                    ui.button(
                        t("rc.title"), icon="compare_arrows", on_click=compare
                    ).props("no-caps data-testid=compare-run")
            except Exception:
                problem()

        async def compare():
            nonlocal token
            invalidate()
            token = CancelToken()
            ticket = serial
            args = configs()
            try:
                rules = [
                    rc.Rule(
                        left=f,
                        right=p.value,
                        key=k.value,
                        absolute=a.value,
                        relative=b.value,
                        unit=u.value,
                        factor=scale.value,
                    )
                    for f, p, k, a, b, u, scale in draft
                    if p.value
                ]

                def reload():
                    return rc.reconcile(
                        *(read_source(state, x, token) for x in args), rules, token
                    )

                result = await run.io_bound(reload)
                if ticket != serial:
                    return
                status.set_text(
                    " · ".join(
                        f"{r.identity[:40]} · {r.read_at} · {len(r.rows)}"
                        for r in (result.left, result.right)
                    )
                )
                with results:
                    with ui.row().classes("items-center"):
                        ui.label(
                            " · ".join(
                                f"{t('rc.' + k)} {v}" for k, v in result.counts.items()
                            )
                        ).props("data-testid=compare-count")
                        ui.button(
                            t("m.export"),
                            on_click=lambda: ui.download(
                                result.export(), "comparison.json"
                            ),
                        ).props("outline no-caps")

                        def save():
                            aid = store.get_or_create_application(app.value.strip())
                            with store.engine.begin() as conn:
                                objects.replace(
                                    conn,
                                    aid,
                                    "comparison",
                                    {
                                        "app": app.value.strip(),
                                        "rules": [
                                            r.model_dump(mode="json") for r in rules
                                        ],
                                        "sources": args,
                                    },
                                )
                            ui.notify(t("rc.save"))

                        ui.button(t("rc.save"), on_click=save).props("flat no-caps")
                    with ui.expansion(t("rc.map")):
                        ui.label(
                            json.dumps(result.schema, default=str, ensure_ascii=False)
                        ).classes("break-all")
                    search = ui.input(t("wc.status")).props("clearable dense")
                    rows = [
                        {
                            "id": i,
                            "key": str(d.key),
                            "status": str(t("rc." + d.status)),
                            "x": str(d.multiplicity),
                            "Δ": str(d.changes)
                            if d.changes
                            else str(d.left or d.right),
                        }
                        for i, d in enumerate(result.differences)
                    ]
                    if not rows:
                        return
                    grid = (
                        ui.table(
                            rows=rows,
                            row_key="id",
                            selection="multiple",
                            pagination=8,
                            on_select=lambda: corrections.clear(),
                        )
                        .props("dense flat")
                        .classes("w-full")
                    )
                    search.bind_value_to(grid, "filter")
                    if (
                        not any(r.key for r in rules)
                        or result.left.partial
                        or result.right.partial
                    ):
                        return
                    if not (result.left.writable or result.right.writable):
                        return
                    reverse = ui.checkbox(
                        t("rc.reverse"), on_change=lambda: corrections.clear()
                    )

                    def preview():
                        corrections.clear()
                        ids = [r["id"] for r in grid.selected]
                        backwards = reverse.value
                        try:
                            ops = rc.operations(result, ids, backwards)
                            with corrections:
                                ui.label(
                                    (
                                        result.left if backwards else result.right
                                    ).identity
                                )
                                ui.table(
                                    rows=[
                                        {
                                            "op": o.kind,
                                            "key": str(o.pk_values),
                                            "old": str(o.expected),
                                            "new": str(o.values),
                                        }
                                        for o in ops
                                    ],
                                    pagination=8,
                                ).classes("w-full")
                                confirm = ui.checkbox(t("rc.delete"))
                                confirm.set_visibility(
                                    any(o.kind == "delete" for o in ops)
                                )

                                async def apply():
                                    go.disable()
                                    try:
                                        if ticket != serial:
                                            return
                                        await run.io_bound(
                                            rc.apply,
                                            result,
                                            ids,
                                            reload,
                                            reverse=backwards,
                                            delete=confirm.value,
                                            before_commit=lambda _: token.check(),
                                        )
                                        if ticket == serial:
                                            await compare()
                                    except Exception:
                                        problem()
                                        go.enable()

                                go = ui.button(t("rc.apply"), on_click=apply).props(
                                    "no-caps data-testid=compare-apply"
                                )
                        except Exception:
                            problem()

                    ui.button(t("rc.review"), on_click=preview).props(
                        "outline no-caps data-testid=compare-preview"
                    )
            except Exception:
                problem()

    dlg.open()
    for src, table, path, number in inputs:
        table.set_visibility(src.value.startswith("db/"))
        path.set_visibility(src.value == "snapshot")
        await tables(src.value, table)
