"""Review without sending a second request or executing model output."""

from __future__ import annotations

import json

from nicegui import run, ui

from dbvisual.app.ai.applications import apply, findings
from dbvisual.app.definitions import KIND_ROUTES
from dbvisual.i18n import t
from dbvisual.meta import objects


def proposal(assistant, raw, plan):
    version = assistant.version
    with (
        ui.dialog().props("persistent") as dialog,
        ui.card().classes("w-[880px] max-w-full"),
    ):
        ui.label(t("ap.title")).classes("text-xl")
        name = ui.input(
            t("applications.applications_76c74b"), value=raw.name or raw.table
        ).classes("w-full")
        ui.label(f"{raw.table} · {raw.group[0]} · {raw.alias} = {raw.measure}").classes(
            "font-mono break-all"
        )
        columns = next(
            d.data["spec"]["columns"] for d in plan.items if d.key == "sheet"
        )
        if raw.columns:
            added = [c["name"] for c in columns if c["name"] not in raw.columns]
            if added:
                ui.label(f"{t('m.key')} · + {', '.join(added)}").props(
                    "data-testid=ai-required-keys"
                )
        controls = {}
        for d in plan.items:
            with ui.row().classes("items-center w-full"):
                toggle = ui.checkbox(d.key, value=d.key != "notebook")
                label = ui.input(value=d.name).props("dense").classes("grow")
                if d.needs:
                    ui.label(" ← " + ", ".join(d.needs))
                controls[d.key] = (toggle, label)
            with ui.expansion("+ " + d.name).classes("w-full"):
                ui.code(
                    json.dumps(d.data, ensure_ascii=False, indent=2), language="json"
                ).classes("w-full max-h-52 overflow-auto")
        rule = ui.checkbox(t("auto.title") + " · " + t("auto.pause"))
        error = ui.label().classes("text-negative")

        async def save():
            if version != assistant.version or assistant.thread.plan is not raw:
                error.set_text(t("workspace.ai_changed"))
                return
            try:
                _, fresh = await assistant.validated(raw)
                if (
                    version != assistant.version
                    or assistant.thread.plan is not raw
                    or fresh.model.signature != plan.signature
                ):
                    raise ValueError("revision")
                _, meta = assistant.context(True)
                aid = apply(
                    assistant.state.store,
                    plan,
                    meta,
                    name=name.value.strip(),
                    accepted=[k for k, (b, _) in controls.items() if b.value],
                    labels={k: v.value for k, (_, v) in controls.items()},
                    task=rule.value,
                )
                dialog.close()
                assistant.discard()
                ui.notify(f"{t('wc.saved')} · {aid}")
            except Exception:
                error.set_text(t("workspace.ai_changed") + " · " + t("ap.invalid"))

        with ui.row():
            ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(t("wc.save"), on_click=save).props(
                "no-caps data-testid=ai-app-save"
            )
    dialog.open()


def join_actions(state, row, clause, dialog):
    from dbvisual.app.ai.applications import check_join, join_context

    try:
        cid, scope = join_context(row, clause)
    except ValueError:
        return
    status = ui.label().props("role=status data-testid=ai-join-status")

    async def verify():
        button.disable()
        ask.set_visibility(False)
        try:
            repeated = await run.io_bound(check_join, state, row, clause)
            if not dialog.value:
                return
            status.set_text(t("ap.repeated" if repeated else "ap.unique"))
            ask.set_visibility(repeated)
        except Exception:
            status.set_text(t("ap.unverified"))
            ask.set_visibility(False)
        finally:
            button.enable()

    def explain():
        from dbvisual.app.workspace import current

        tab = current()
        latest = state.store.get_definition(row["id"])
        if not tab or not latest or latest["queryspec_json"] != row["queryspec_json"]:
            status.set_text(t("workspace.ai_changed"))
            return
        dialog.close()
        with tab.owner.client:
            panel = tab.owner.assistant
            panel.pick(cid, "review", dialog=dialog)
            if not panel.thread.draft and not panel.thread.turns:
                panel.thread.narrow(scope)
                panel.thread.draft = f"{t('ap.question')} {clause}"
            panel.open()

    button = ui.button(t("ap.check_join"), on_click=verify).props(
        "outline no-caps data-testid=ai-join-check"
    )
    ask = ui.button(t("ap.consult"), on_click=explain).props(
        "outline no-caps data-testid=ai-join-ask"
    )
    ask.set_visibility(False)


def review_button(state, aid):
    async def review():
        with ui.dialog() as dialog, ui.card().classes("w-[840px] max-w-full"):
            ui.label(t("ap.review")).classes("text-xl")
            panel = ui.column().classes("w-full")
            spinner = ui.spinner()
            dialog.open()
            try:
                checks = await run.io_bound(lambda: list(findings(state, aid)))
                if not dialog.value:
                    return
                with panel:
                    if not checks:
                        ui.label(t("ap.none"))
                    for row, key, text in checks[:200]:
                        with ui.row():
                            ui.label(t("ap." + key))
                            if row:
                                ui.link(
                                    row["name"],
                                    KIND_ROUTES[row["kind"]] + "/" + str(row["id"]),
                                )
                            ui.label(text).classes("font-mono break-all")
                            if row and key == "join":
                                join_actions(state, row, text, dialog)
                    for d in objects.items(state.store, aid, "notebook_draft").values():
                        with ui.expansion(t("pkg.idle") + " · " + d["name"]).classes(
                            "w-full"
                        ):
                            ui.code(d["code"], language="python")

                            def create(draft):
                                from dbvisual.app.notebook_store import (
                                    create_notebook,
                                    free_name,
                                )

                                source = state.store.get_definition(
                                    draft["definition_id"]
                                )
                                if not source or source["app_id"] != aid:
                                    return
                                name = create_notebook(
                                    free_name(draft["name"] or "Notebook"),
                                    {"kind": "sheet", "definition_id": source["id"]},
                                    code=draft["code"],
                                )
                                ui.notify(name)

                            ui.button(
                                t("wc.draft"), on_click=lambda d=d: create(d)
                            ).props("outline no-caps")
            except Exception:
                with panel:
                    ui.label(t("ap.invalid")).classes("text-negative")
            finally:
                spinner.delete()

    ui.button(t("ap.review"), icon="fact_check", on_click=review).props(
        "outline no-caps data-testid=ai-app-review"
    )
