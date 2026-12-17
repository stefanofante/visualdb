"""Workspace-scoped, review-first assistant panel."""

from __future__ import annotations

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

from nicegui import run, ui

from dbvisual.app.ai import transport
from dbvisual.app.ai.configuration import ai_settings_dialog, configuration
from dbvisual.app.ai.conversation import (
    SENSITIVE,
    Thread,
    authorized_rows,
    dumps,
    fingerprint,
    schema_signature,
)
from dbvisual.app.ai.proposals import SYSTEM, Proposal, compile_draft
from dbvisual.app.ai.provider import PROVIDER_LABELS
from dbvisual.app.ai.settings import get_ai_config, get_api_key
from dbvisual.app.app_settings import get_setting, set_setting
from dbvisual.app.identity import get_identity
from dbvisual.app.state import get_state
from dbvisual.i18n import t

__all__ = ["Assistant", "ai_settings_dialog", "shortcut"]


def a(key):
    return t("workspace.ai_" + key)


def shortcut(task, cid=None, dialog=None, receive=None):
    from dbvisual.app.workspace import current

    tab = current()
    if not tab:
        return
    if dialog:
        dialog.close()
    with tab.owner.client:
        panel = tab.owner.assistant
        panel.pick(cid or tab.owner.active.cid, task, dialog, receive)
        panel.open()


def _context(tab):
    parsed = urlsplit(tab.url)
    route, _, identifier = parsed.path.rpartition("/")
    if "analysis" in parse_qs(parsed.query):
        return "chart"
    return {
        "/forms": "form",
        "/reports": "report",
        "/sheets": "sheet",
        "/notebooks": "notebook",
    }.get(
        route,
        "schema"
        if parsed.path == "/schema"
        else "sheet"
        if parsed.path.startswith(("/acustica/", "/demo/"))
        else "report",
    )


class Assistant:
    def __init__(self, window):
        self.window = window
        self.state = get_state()
        self.sessions = {}
        self.target = None
        self.pending = None
        self.version = 0
        self.tab = None
        self.key = None
        self.dialog = None
        self.receiver = None
        self.selected = {}
        self.setting = False
        self.width = max(320, min(720, int(get_setting("assistant_width", 392))))
        self.button = (
            ui.button(a("title"), icon="auto_awesome", on_click=self.toggle)
            .props("flat dense no-caps color=white data-testid=ai-assistant")
            .classes("shrink-0")
        )
        window.client.on_delete(self.cancel)

    def mount(self):
        ui.add_css("""
        .dbv-assistant .q-field {width:100%;min-width:0}
        .dbv-assistant .q-btn__content {white-space:normal;text-align:left}
        .dbv-assistant :focus-visible {outline:2px solid #2694e4;outline-offset:2px}
        .dbv-assistant .nicegui-column{min-width:0}
        .dbv-assistant .q-drawer__content{overflow:auto}
        .body--dark .dbv-assistant .q-btn.text-primary,
        .body--dark .dbv-assistant .q-field--focused .q-field__label,
        .body--dark .dbv-assistant .q-field--focused .q-field__control{color:#8ed2ff!important}
        .dbv-assistant-heading{position:sticky;top:0;z-index:3;background:white}
        .body--dark .dbv-assistant-heading{background:var(--q-dark,#1d1d1d)}
        @media(max-height:500px){
          [data-testid=ai-panel]{padding:4px!important}
          [data-testid=ai-panel] .nicegui-column{gap:4px!important}
          [data-testid=ai-draft] textarea{max-height:62px}
        }
        .dbv-assistant-resize{position:absolute;left:0;top:0;width:6px;height:100%;cursor:ew-resize;z-index:2}
        .dbv-assistant-resize:hover{background:#3591d855}
        @media(max-width:570px){.dbv-selector{max-width:22vw}.dbv-assistant{max-width:100vw}
        [data-testid=workspace-home] .block{display:none}}
        """)
        with (
            ui.right_drawer(value=False, bordered=True)
            .classes("dbv-assistant")
            .props(f"width={self.width} breakpoint=880") as self.drawer
        ):
            ui.element("div").classes("dbv-assistant-resize").props(
                "tabindex=0 role=separator aria-orientation=vertical"
            ).on(
                "pointerdown",
                js_handler="""e=>{
                e.preventDefault();document.addEventListener('pointerup',ev=>emitEvent('ai-width',innerWidth-ev.clientX),{once:true})}""",
            ).on(
                "keydown",
                js_handler="""e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();
                 emitEvent('ai-width',innerWidth-e.target.getBoundingClientRect().left+(e.key==='ArrowRight'?-24:24))}}""",
            )
            ui.on("ai-width", self.resize)
            with (
                ui.column()
                .classes("w-full gap-2 p-3 break-words")
                .props("data-testid=ai-panel") as box
            ):
                box.on("keydown.escape", self.hide)
                with ui.row().classes(
                    "items-center w-full gap-1 flex-nowrap dbv-assistant-heading"
                ):
                    ui.label(a("title")).classes("font-semibold text-lg")
                    ui.space()
                    ui.button(icon="settings", on_click=self.setup).props(
                        "flat dense data-testid=ai-settings"
                    ).tooltip(a("setup"))
                    ui.button(icon="close", on_click=self.hide).props(
                        "dense flat data-testid=ai-close"
                    ).tooltip(t("analysis_view.close_bbfa77"))
                self.content = ui.column().classes("w-full gap-2")
        if get_setting("assistant_open", False):
            ui.timer(0.3, self.open, once=True)

    def resize(self, event):
        self.width = max(320, min(720, int(event.args)))
        self.drawer.props["width"] = self.width
        self.drawer.update()
        set_setting("assistant_width", self.width)

    def cancel(self):
        self.version += 1
        if self.pending and not self.pending.done():
            self.pending.cancel()
        self.pending = None

    def toggle(self):
        self.hide() if self.drawer.value else self.open()

    def hide(self):
        self.cancel()
        self.drawer.hide()
        set_setting("assistant_open", False)
        self.content.clear()
        self.setting = False
        ui.run_javascript(f"getHtmlElement({self.button.id})?.focus()")
        if self.dialog and not self.dialog.is_deleted:
            self.dialog.open()

    def open(self):
        self.drawer.show()
        set_setting("assistant_open", True)
        self.sync(force=True)
        ui.run_javascript(
            """setTimeout(()=>document.querySelector('[data-testid=ai-panel] textarea')?.focus(),250)"""
        )

    def sync(self, force=False):
        tab = self.window.active
        if not tab:
            return
        if self.tab is not tab:
            self.cancel()
            self.setting = False
            self.receiver = self.dialog = None
            self.tab = tab
        target = tab.cid or self.selected.get(tab.token)
        if self.dialog is not None:
            target = self.target
        active_tokens = {s.token for s in self.window.tabs}
        self.sessions = {
            k: v for k, v in self.sessions.items() if k[0] in active_tokens
        }
        token = self.context_key(tab, target)
        if token != self.key or force:
            self.pick(target, dialog=self.dialog, receive=self.receiver)

    def context_key(self, tab, cid):
        row = self.window.rows.get(cid) or {}
        return (
            tab.token,
            cid,
            row.get("resource_id"),
            get_identity(),
            getattr(self.dialog, "id", None),
        )

    def pick(self, cid, task=None, dialog=None, receive=None):
        self.cancel()
        self.tab = self.window.active
        unassigned = (
            self.thread
            if cid
            and self.key
            and self.key[0] == self.tab.token
            and self.key[1] is None
            and not self.dialog
            and not dialog
            else None
        )
        self.target = cid
        self.dialog, self.receiver = dialog, receive
        self.selected[self.tab.token] = cid
        self.key = self.context_key(self.tab, cid)
        self.thread = self.sessions.setdefault(
            self.key, Thread(task=_context(self.tab))
        )
        if unassigned and not self.thread.draft and not self.thread.turns:
            self.thread.draft, unassigned.draft = unassigned.draft, ""
            self.thread.task = unassigned.task
        if task:
            self.thread.task = task
        self.setting = False
        self.render()

    def setup(self):
        self.cancel()
        self.setting = not self.setting
        self.render()

    def clear(self):
        self.sessions.pop(self.key, None)
        self.pick(self.target, self.thread.task, self.dialog, self.receiver)

    def context(self, refresh=False):
        from dbvisual.app.rls import open_identity
        from dbvisual.app.sheet_service import resolve_saved_engine

        row = self.state.store.get_connection(self.target)
        if (
            not row
            or self.context_key(self.tab, self.target) != self.key
            or row.get("resource_id") != self.key[2]
        ):
            raise ValueError(a("changed"))
        binding = getattr(self.tab, "assistant_grid", None)
        _, settings = open_identity(row, binding[1].rls if binding else False)
        return resolve_saved_engine(
            row, self.state.secrets, refresh=refresh, session_settings=settings
        )

    def render(self):
        self.content.clear()
        if not self.drawer.value:
            return
        session = self.thread
        cfg = get_ai_config()
        with self.content:
            if self.setting:
                configuration(self.setup)
                return
            if not self.tab.cid or self.tab.cid != self.target:
                ui.select(
                    self.window.names,
                    value=self.target if self.target in self.window.names else None,
                    label=a("none"),
                    on_change=lambda e: self.pick(e.value, session.task),
                ).props("dense outlined data-testid=ai-db")
            else:
                ui.label(self.window.names.get(self.target, "")).classes(
                    "font-semibold"
                )
            ui.label(
                str(self.tab.title)
                + " · "
                + PROVIDER_LABELS[cfg.provider]
                + " · "
                + cfg.model
            ).classes("text-xs")
            if cfg.endpoint:
                ui.label(cfg.endpoint).classes("text-xs break-all")
            if not cfg.enabled or not cfg.tested:
                ui.button(a("setup"), icon="settings", on_click=self.setup).props(
                    "outline dense no-caps data-testid=ai-setup"
                )
            tasks = {
                "application": t("ap.title"),
                "review": t("ap.review"),
                "report": a("report"),
                "schema": t("workspace.structure"),
                "sheet": t("navigation.53bc47a77acc"),
                "form": t("navigation.80446347ede5"),
                "dashboard": t("workspace.output_dashboard"),
                "chart": t("designer.chart"),
                "notebook": t("navigation.cbe152fdfb8a"),
            }
            ui.select(
                tasks, value=session.task, label=a("task"), on_change=self.task_changed
            ).props("dense outlined")
            with ui.row().classes("gap-1 w-full items-center"):
                if self.target:
                    ui.button(
                        a("same"), icon="table_chart", on_click=self.choose
                    ).props("flat dense no-caps data-testid=ai-scope")
                ui.button(icon="add_comment", on_click=self.clear).props(
                    "flat dense"
                ).tooltip(a("new"))
                ui.button(icon="delete_sweep", on_click=self.clear).props(
                    "flat dense"
                ).tooltip(a("clear"))
            if session.scope:
                ui.label(
                    " · ".join(
                        f"{k} ({', '.join(v)})" for k, v in session.scope.items()
                    )
                ).classes("text-xs")
            if session.turns:
                with ui.expansion(a("title") + " · " + str(len(session.turns))).classes(
                    "w-full"
                ):
                    for turn in session.turns:
                        ui.label(turn["request"]).classes("font-semibold")
                        if "reply" in turn:
                            ui.label(turn["reply"]).classes("whitespace-pre-wrap")
            self.status = ui.label("").props("role=status").classes("text-sm")
            if session.plan:
                self.show_plan(session.plan)
            self.entry = ui.textarea(
                label=a("ask"), value=session.draft, on_change=self.edit
            ).props("outlined dense rows=3 data-testid=ai-draft")
            example = t("ap.question") if session.task=="review" else a("describe" if session.task == "report" else session.task)
            ui.button(
                example, on_click=lambda: self.entry.set_value(str(example))
            ).props("flat dense no-caps align=left").classes("text-sm")
            if session.task == "schema":
                ui.button(
                    a("tables"), on_click=lambda: self.entry.set_value(str(a("tables")))
                ).props("flat dense no-caps")
            self.include = None
            snippets = getattr(self.tab, "assistant_code", None)
            if snippets:
                self.include = ui.select(
                    list(snippets()), label=a("include"), clearable=True
                ).props("dense")
            with ui.row().classes("w-full items-center gap-1"):
                ui.button(
                    a("review"), icon="visibility", on_click=lambda: self.review(False)
                ).props("dense no-caps data-testid=ai-review")
                if getattr(self.tab, "assistant_grid", None):
                    ui.button(a("attach"), on_click=lambda: self.review(True)).props(
                        "flat dense no-caps data-testid=ai-attach"
                    )
            ui.label(a("excluded")).classes("text-xs")
            self.stop = ui.button(
                a("cancel"), icon="stop", on_click=self.stop_request
            ).props("outline dense no-caps")
            self.stop.set_visibility(False)

    def task_changed(self, e):
        self.cancel()
        if self.thread.mapping:
            self.thread.narrow({})
        self.thread.task = e.value
        self.render()

    def edit(self, event):
        self.thread.draft = event.value
        if self.pending:
            self.stop_request()

    def stop_request(self):
        self.cancel()
        self.stop.set_visibility(False)
        self.status.set_text(a("retry"))

    async def choose(self):
        rev = self.version
        try:
            _, metadata = await run.io_bound(self.context, True)
        except Exception:
            self.status.set_text(a("changed"))
            return
        if rev != self.version:
            return
        tables = sorted(metadata.tables)
        if not tables:
            self.status.set_text(a("tables"))
            return
        scope = self.thread.scope
        initial = list(scope)
        if not initial:
            query = parse_qs(urlsplit(self.tab.url).query)
            initial = [name for name in query.get("table", []) if name in tables]
        from dbvisual.app.ai.conversation import import_choices

        choices={}
        if self.thread.task=="application":
            available=await run.io_bound(lambda:list(import_choices(self.state.store,self.target,metadata)))
            choices={stamp[1]:(stamp,title,cols) for stamp,title,cols in available}
        if rev!=self.version:
            return
        selected=self.thread.mapping[1] if self.thread.mapping and self.thread.mapping[1] in choices else None
        with ui.dialog() as dialog, ui.card().classes("w-[680px] max-w-full"):
            ui.label(a("scope")).classes("font-semibold")
            picker = (
                ui.select(
                    tables,
                    value=initial,
                    multiple=True,
                    with_input=True,
                    label=a("same"),
                )
                .props("use-chips outlined data-testid=ai-tables")
                .classes("w-full")
            )
            def choose_mapping(e):
                fields.clear()
                cols=choices[e.value][2] if e.value else {}
                picker.set_options(list(cols) if cols else tables,value=list(cols))
                update()

            mapping=ui.select({k:entry[1] for k,entry in choices.items()},clearable=True,value=selected,label=t("x.mappings"),on_change=choose_mapping).classes("w-full").props("dense outlined data-testid=ai-import")
            mapping.set_visibility(bool(choices))
            if selected:
                picker.set_options(list(choices[selected][2]),value=initial)
            container = ui.column().classes("w-full gap-2")
            fields = {}

            def update():
                container.clear()
                fields.clear()
                with container:
                    for name in picker.value or []:
                        options = [
                            c.name
                            for c in metadata.tables[name].c
                            if not SENSITIVE.search(c.name) and (not mapping.value or c.name in choices[mapping.value][2].get(name,()))
                        ]
                        fields[name] = (
                            ui.select(
                                options,
                                value=[
                                    n for n in scope.get(name, options) if n in options
                                ],
                                label=name,
                                multiple=True,
                                with_input=True,
                            )
                            .props("dense use-chips")
                            .classes("w-full")
                        )

            def accept():
                dialog.close()
                if rev == self.version:
                    self.thread.narrow(
                        {k: list(v.value) for k, v in fields.items() if v.value},
                        choices[mapping.value][0] if mapping.value else None,
                    )
                    self.render()

            picker.on_value_change(update)
            update()
            with ui.row():
                ui.button(t("common.save"), on_click=accept).props(
                    "data-testid=ai-scope-save"
                )
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()

    def prepare(self, private):
        cfg = get_ai_config()
        session = self.thread
        if not cfg.enabled:
            raise transport.ProviderError("disabled")
        engine, meta = self.context(True)
        schema = schema_signature(meta, session.scope)
        key = (
            ""
            if cfg.provider == "chatgpt"
            else get_api_key(self.state.secrets, transport.scope(cfg))
        )
        code = None
        if self.include and self.include.value:
            code = getattr(self.tab, "assistant_code")()[self.include.value]
        rows = (
            authorized_rows(self.tab, session.scope, engine, meta) if private else None
        )
        from dbvisual.app.ai.conversation import authorized_schema

        text = session.request(rows, code, authorized_schema(session,self.state.store,self.target,meta))
        from dbvisual.app.ai.applications import REVIEW_SYSTEM
        from dbvisual.app.ai.applications import SYSTEM as application_system
        system = {"application": application_system, "review": REVIEW_SYSTEM}.get(session.task, SYSTEM)
        prepared = transport.request(cfg, key, system, text)
        return cfg, prepared, schema, len(rows or []), bool(rows or code)

    async def review(self, private):
        if not get_ai_config().enabled:
            self.setup()
            return
        if not self.target:
            self.status.set_text(a("none"))
            return
        if not self.thread.draft.strip():
            self.status.set_text(a("ask"))
            return
        if not self.thread.scope and self.thread.task not in {"schema", "notebook"}:
            await self.choose()
            return
        rev = self.version
        try:
            cfg, request, schema, count, sensitive = await run.io_bound(
                self.prepare, private
            )
        except transport.ProviderError as exc:
            self.status.set_text(str(exc))
            return
        except Exception:
            self.status.set_text(a("limit" if private else "changed"))
            return
        if rev != self.version:
            return
        mark = fingerprint([request, schema])
        with ui.dialog() as dialog, ui.card().classes("w-[780px] max-w-full gap-2"):
            ui.label(a("review")).classes("text-lg font-semibold")
            ui.label(request[0] + " · " + cfg.model).classes("break-all")
            ui.label(a("cost")).classes("text-sm")
            body = request[2]
            text = (
                body["contents"][0]["parts"][0]["text"]
                if cfg.provider == "google"
                else body["messages"][-1]["content"]
            )
            ui.label(json.dumps(json.loads(text), indent=2, ensure_ascii=False)).style(
                "white-space:pre-wrap;overflow-wrap:anywhere"
            ).classes(
                "p-2 font-mono text-xs max-h-60 overflow-auto border rounded w-full"
            ).props("data-testid=ai-payload")
            with ui.expansion(a("code")).classes("w-full"):
                ui.label(json.dumps(body, ensure_ascii=False, indent=2)).classes(
                    "font-mono text-xs break-all"
                )
            ui.label(a("excluded")).classes("text-xs")
            consent = None
            if count:
                ui.label(
                    f"{count} / 20 · {len(dumps(json.loads(text)['selected_rows']).encode())} / 8192 B"
                )
                consent = ui.checkbox(a("allow"), value=False)

            def submit():
                if count and not consent.value:
                    return
                if rev != self.version:
                    return
                dialog.close()
                self.cancel()
                self.stop.set_visibility(True)
                self.status.set_text(t("workspace.reading"))
                self.pending = asyncio.create_task(
                    self.submit(private, mark, self.version, sensitive)
                )

            with ui.row():
                send = ui.button(a("send"), on_click=submit).props(
                    "data-testid=ai-send"
                )
                if consent:
                    send.bind_enabled_from(consent, "value")
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
            dialog.on("hide", lambda: ui.timer(0.2, dialog.delete, once=True))
        dialog.open()

    async def submit(self, private, mark, rev, sensitive):
        try:
            cfg, request, schema, _, _ = await run.io_bound(self.prepare, private)
            if rev != self.version:
                return
            if mark != fingerprint([request, schema]):
                raise ValueError

            def stream(text):
                if rev == self.version and not self.status.is_deleted:
                    self.status.set_text(text)

            response = await transport.send(cfg, request, progress=stream)
            if rev != self.version:
                return
            plan = Proposal.parse(response)
            if self.thread.task == "review" and (plan.kind != "explain" or not plan.text.strip()):
                raise ValueError("review")
            if self.thread.task == "application" and plan.kind not in {"application","explain"}:
                raise ValueError("proposal")
            engine, meta = await run.io_bound(self.context, True)
            if rev != self.version:
                return
            if cfg != get_ai_config() or schema != schema_signature(
                meta, self.thread.scope
            ):
                raise ValueError
            draft = compile_draft(
                plan,
                self.target,
                self.thread.scope,
                meta,
                engine.dialect,
                self.state.store,
            )
            self.thread.receive(plan, sensitive)
            self.thread.source = schema
            self.render()
            if draft.kind == "explain":
                self.status.set_text(str(draft.model))
            elif plan.save:
                with self.window.client:
                    await self.accept(plan)
        except asyncio.CancelledError:
            return
        except transport.ProviderError as exc:
            if rev == self.version:
                self.status.set_text(str(exc) + " " + str(a("retry")))
        except Exception:
            if rev == self.version:
                self.status.set_text(str(a("invalid")) + " " + str(a("retry")))
        finally:
            if rev == self.version:
                self.pending = None
                self.stop.set_visibility(False)

    def show_plan(self, plan):
        with ui.card().classes("w-full p-2 gap-1 border shadow-none"):
            ui.label(plan.name or plan.table or a("code")).classes("font-semibold")
            ui.label(
                " · ".join(
                    filter(
                        None,
                        [
                            plan.table,
                            plan.join,
                            *plan.joins,
                            *plan.group,
                            plan.aggregate,
                            plan.field,
                            plan.measure,
                            plan.chart.type if plan.chart else "",
                            *plan.columns,
                            *plan.formulas,
                            *(block.field for block in plan.blocks),
                            *(obj.name for obj in plan.tables),
                        ],
                    )
                )
            ).classes("text-sm")
            if plan.minimum:
                ui.label(f"COUNT ≥ {plan.minimum}").classes("text-xs")
            if plan.descending:
                ui.icon("sort_by_alpha").tooltip("↓")
            with ui.row().classes("gap-1 items-center"):
                ui.button(
                    a("accept"), icon="edit", on_click=lambda: self.accept(plan)
                ).props("dense no-caps data-testid=ai-accept")
                ui.button(icon="tune", on_click=lambda: self.revise(plan)).props(
                    "flat dense"
                ).tooltip(a("edited"))
                ui.button(icon="undo", on_click=self.undo).props("flat dense").tooltip(
                    t("workspace.undo")
                )
                ui.button(icon="delete_outline", on_click=self.discard).props(
                    "flat dense"
                ).tooltip(a("detach"))

    def discard(self):
        self.thread.reset()
        self.render()

    def undo(self):
        self.thread.undo()
        self.render()

    async def validated(self, plan):
        rev = self.version
        engine, meta = await run.io_bound(self.context, True)
        if (
            rev != self.version
            or self.window.active is not self.tab
            or self.thread.source != schema_signature(meta, self.thread.scope)
        ):
            raise ValueError(a("changed"))
        if self.thread.mapping:
            from dbvisual.app.ai.conversation import authorized_schema
            authorized_schema(self.thread,self.state.store,self.target,meta)
        draft = compile_draft(
            plan, self.target, self.thread.scope, meta, engine.dialect, self.state.store
        )
        return engine, draft

    def revise(self, plan):
        with ui.dialog() as dialog, ui.card().classes("w-[650px] max-w-full"):
            ui.label(a("edited")).classes("font-semibold")
            text = (
                ui.textarea(value=plan.model_dump_json(exclude_defaults=True, indent=2))
                .props("outlined rows=15")
                .classes("font-mono w-full")
            )
            problem = ui.label().classes("text-negative")

            async def accept():
                try:
                    draft = Proposal.parse(text.value)
                    await self.validated(draft)
                except Exception:
                    problem.set_text(a("invalid"))
                    return
                self.thread.push(draft, private=True)
                dialog.close()
                self.render()

            with ui.row():
                ui.button(a("recheck"), on_click=accept)
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()

    async def accept(self, plan):
        try:
            engine, draft = await self.validated(plan)
        except Exception:
            self.status.set_text(a("changed"))
            return
        if draft.kind == "application":
            from dbvisual.app.ai.application_ui import proposal
            with self.window.client:
                proposal(self, plan, draft.model)
            return
        if draft.kind == "schema":
            self.ddl_review(plan, engine, draft)
            return
        if self.receiver and draft.kind == "report":
            receiver = self.receiver
            self.receiver = None
            receiver(draft.model)
            self.hide()
            return
        with self.window.client:
            self.named(plan, draft)

    def named(self, plan, draft):
        from dbvisual.app.components.common import (
            application_inputs,
            save_new_definition,
        )
        from dbvisual.app.notebook_store import (
            create_notebook,
            notebook_url,
        )

        rev = self.version
        with ui.dialog() as dialog, ui.card().classes("w-[680px] max-w-full gap-2"):
            ui.label(a("named")).classes("font-semibold text-lg")
            ui.label(self.window.names[self.target]).classes("text-sm")
            name = (
                ui.input(t("designer.label"), value=plan.name or plan.table)
                .classes("w-full")
                .props("data-testid=ai-name")
            )
            if draft.kind == "notebook":
                ui.label(a("code_warning")).classes("text-amber-700")
                inputs = {}
                for item in self.state.store.list_definitions():
                    if item["kind"] not in ("report", "sheet"):
                        continue
                    data = json.loads(item["queryspec_json"])
                    if data.get("connection_id") == self.target:
                        inputs[item["id"]] = item
                selected = next(
                    (
                        k
                        for k, v in inputs.items()
                        if urlsplit(self.tab.url).path == f"/{v['kind']}s/{k}"
                    ),
                    None,
                )
                source = (
                    ui.select(
                        {
                            k: f"{v['kind']} · {v['name']} · {k}"
                            for k, v in inputs.items()
                        },
                        label="dbv.read()",
                        value=selected,
                        with_input=True,
                        clearable=True,
                    )
                    .classes("w-full")
                    .props("data-testid=ai-input")
                )
                code = (
                    ui.textarea(value=draft.model)
                    .props("rows=9 outlined")
                    .classes("font-mono w-full")
                )
                if append := getattr(self.tab, "assistant_append", None):

                    def insert():
                        import ast

                        if rev != self.version or plan != self.thread.plan:
                            return
                        try:
                            ast.parse(code.value)
                            append(code.value)
                        except Exception:
                            error.set_text(a("invalid"))
                            return
                        dialog.close()

                    ui.button(t("workspace.output_insert"), on_click=insert).props(
                        "outline no-caps"
                    )
            else:
                app, new_app = application_inputs()
                ui.label(" · ".join(draft.fields)).classes("font-semibold")
                if draft.sql:
                    with ui.expansion("SQL").classes("w-full"):
                        ui.code(draft.sql[0], language="sql").classes("w-full")
                if draft.kind == "form":
                    with (
                        ui.element("div")
                        .classes("w-full gap-1")
                        .style(
                            "display:grid;grid-template-columns:repeat(12,minmax(0,1fr))"
                        )
                    ):
                        for element in draft.model.layout:
                            ui.label(element.label or element.field).style(
                                f"grid-column:span {element.width}"
                            ).classes("border rounded p-2")
                if plan.chart:
                    ui.label(f"{plan.chart.type} · {plan.chart.x} / {plan.chart.y}")
                for k, v in plan.formulas.items():
                    ui.label(k + " = " + v)
                ui.button(
                    a("edited"),
                    icon="tune",
                    on_click=lambda: (dialog.close(), self.revise(plan)),
                ).props("flat")
            error = ui.label().classes("text-negative")

            async def save():
                if rev != self.version or plan != self.thread.plan:
                    error.set_text(a("changed"))
                    return
                save_button.disable()
                try:
                    _, fresh = await self.validated(plan)
                    if fresh.kind == "notebook":
                        import ast

                        ast.parse(code.value)
                        binding = None
                        if source.value:
                            item = inputs[source.value]
                            if self.state.store.get_definition(item["id"]) != item:
                                raise ValueError
                            binding = dict(kind=item["kind"], definition_id=item["id"])
                        filename = create_notebook(name.value, binding, code=code.value)
                        route = notebook_url(filename)
                    else:
                        problem = save_new_definition(
                            app, new_app, fresh.kind, name.value, fresh.model
                        )
                        if problem:
                            error.set_text(problem)
                            return
                        route = "/" + fresh.kind + "s?db=" + str(self.target)
                    dialog.close()
                    self.window.render()
                    self.window.open(route)
                except Exception:
                    error.set_text(a("invalid"))
                finally:
                    if not save_button.is_deleted:
                        save_button.enable()

            with ui.row():
                save_button = ui.button(
                    t("common.save"), icon="save", on_click=save
                ).props("data-testid=ai-save-object")
                ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
        dialog.open()

    def ddl_review(self, plan, engine, draft):
        from dbvisual.app.pages.schema import _review_and_execute
        from dbvisual.app.workspace import refresh

        position = 0
        version = self.version
        with ui.dialog() as dialog, ui.card().classes("w-[760px] max-w-full"):
            ui.label(a("sql")).classes("text-sm text-amber-700")
            ui.label(self.window.names[self.target]).classes("font-semibold")
            for sql in draft.sql:
                ui.code(sql, language="sql").classes("w-full")
            status = ui.label(f"0 / {len(draft.sql)}")

            def finished():
                nonlocal position
                position += 1
                status.set_text(f"{position} / {len(draft.sql)}")
                if position == len(draft.sql):
                    review.disable()
                    refresh()

            def check():
                if version != self.version or self.tab is not self.window.active:
                    raise ValueError(a("changed"))
                fresh, meta = self.context(True)
                if (
                    self.thread.source != schema_signature(meta, self.thread.scope)
                    or draft.fields[position] in meta.tables
                ):
                    raise ValueError(a("changed"))
                return fresh

            async def next_statement():
                try:
                    fresh = await run.io_bound(check)
                    if version != self.version:
                        raise ValueError
                    _review_and_execute(
                        fresh,
                        draft.sql[position],
                        destructive=True,
                        on_done=finished,
                        guard=check,
                    )
                except Exception:
                    status.set_text(f"{position} / {len(draft.sql)} · {a('changed')}")

            with ui.row():
                review = ui.button(
                    t("schema.review_ddl_d27125"), on_click=next_statement
                )
                ui.button(t("analysis_view.close_bbfa77"), on_click=dialog.close).props(
                    "flat"
                )
        dialog.open()
