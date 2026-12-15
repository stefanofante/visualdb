"""Owner controls for the optional, isolated MCP transports."""

from __future__ import annotations

from datetime import datetime
import json
import sys
import time
from typing import get_args

from nicegui import ui, run

from dbvisual.app.ai.conversation import fingerprint
from dbvisual.app.ai.proposals import Proposal
from dbvisual.app.app_settings import get_setting, set_setting
from dbvisual.app.mcp_access import Grant, Registry, Permission, require
from dbvisual.app.mcp_server import listener
from dbvisual.app.mcp_tools import Gateway, catalog, available_fields
from dbvisual.app.rls import open_identity
from dbvisual.app.sheet_service import resolve_saved_engine
from dbvisual.app.state import get_state
from dbvisual.core.resources import captions
from dbvisual.i18n import t


def m(key):
    return t("workspace.mcp_" + key)


def configuration(transport, port):
    if transport == "http":
        return {
            "url": f"http://127.0.0.1:{port}/mcp",
            "headers": {"Authorization": "Bearer <DBVISUAL_MCP_TOKEN>"},
        }
    args = (
        ["--mcp-stdio"]
        if getattr(sys, "frozen", False)
        else ["-m", "dbvisual.app.mcp_server"]
    )
    return {
        "mcpServers": {
            "dbvisual": {
                "command": sys.executable,
                "args": args,
                "env": {"DBVISUAL_MCP_TOKEN": "<DBVISUAL_MCP_TOKEN>"},
            }
        }
    }


def probe_service(registry, mode):
    """Issue a one-minute capability with no database rights and perform discovery."""
    import os
    import subprocess
    import httpx
    from dbvisual.app.mcp_server import VERSION, META
    from dbvisual.app.ai.conversation import dumps

    grant = Grant(
        client="DBVisual",
        cid=1,
        resource="probe",
        transport=mode,
        profile="",
        identity="",
        expires=int(time.time()) + 60,
    )
    key, token = registry.issue(grant)
    message = dict(
        jsonrpc="2.0",
        method="server/discover",
        id=1,
        params={
            "_meta": {
                META + "protocolVersion": VERSION,
                META + "clientCapabilities": {},
            }
        },
    )
    try:
        if mode == "http":
            require(listener.active)
            with httpx.Client(trust_env=False, timeout=4) as http:
                reply = http.post(
                    f"http://127.0.0.1:{listener.port}/mcp",
                    json=message,
                    headers={
                        "MCP-Protocol-Version": VERSION,
                        "Mcp-Method": "server/discover",
                        "Accept": "application/json, text/event-stream",
                        "Authorization": "Bearer " + token,
                    },
                )
                content = reply.json()
        else:
            conf = configuration(mode, None)["mcpServers"]["dbvisual"]
            env = {
                k: os.environ[k]
                for k in (
                    "PATH",
                    "SYSTEMROOT",
                    "SystemRoot",
                    "HOME",
                    "APPDATA",
                    "LOCALAPPDATA",
                    "USERPROFILE",
                    "TEMP",
                    "TMP",
                    "LANG",
                    "XDG_DATA_HOME",
                )
                if k in os.environ
            }
            proc = subprocess.run(
                [conf["command"], *conf["args"]],
                env=dict(env, DBVISUAL_MCP_TOKEN=token),
                input=(dumps(message) + "\n").encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=16,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            content = json.loads(proc.stdout)
        require(VERSION in content["result"]["supportedVersions"])
    finally:
        registry.revoke(key)


def controls():
    state = get_state()
    registry = Registry()
    gateway = Gateway(state, registry)
    with ui.card().classes("w-full max-w-3xl gap-2").props("data-testid=mcp"):
        ui.label("AI & MCP").classes("font-semibold text-lg")
        ui.label(m("intro")).classes("text-sm")
        with ui.row().classes("w-full items-center gap-2"):
            transport = ui.toggle(
                {"stdio": "stdio", "http": "Streamable HTTP"}, value="stdio"
            )
            port = ui.number(
                "127.0.0.1",
                min=1024,
                max=65535,
                value=get_setting("mcp_port", 8766),
                precision=0,
            ).classes("w-28")
            status = ui.label().props("role=status data-testid=mcp-status")
        error = ui.label().classes("text-negative text-sm")

        def update():
            running = registry.active(transport.value) and (
                transport.value == "stdio" or listener.active
            )
            status.set_text(m("active" if running else "off"))
            port.set_visibility(transport.value == "http")
            port.set_enabled(not running)
            if running and transport.value == "http":
                port.value = listener.port
            start.set_enabled(not running)
            stop.set_enabled(running)

        async def service(active):
            mode = transport.value
            error.set_text("")
            try:
                if mode == "http" and active:
                    number = int(port.value)
                    listener.start(gateway, number)
                    import asyncio

                    for _ in range(50):
                        if listener.active:
                            break
                        await asyncio.sleep(0.05)
                    require(listener.active)
                    set_setting("mcp_port", number)
                registry.enable(mode, active)
                if mode == "http" and not active:
                    await run.io_bound(listener.stop)
            except Exception:
                registry.enable(mode, False)
                error.set_text(m("denied"))
            update()

        async def probe():
            try:
                require(registry.active(transport.value))
                await run.io_bound(probe_service, registry, transport.value)
                error.set_text(m("probe_ok"))
            except Exception:
                error.set_text(m("denied"))

        with ui.row().classes("items-center gap-2"):
            start = ui.button(
                m("start"), icon="play_arrow", on_click=lambda: service(True)
            ).props("dense no-caps data-testid=mcp-start")
            stop = ui.button(
                m("stop"), icon="stop", on_click=lambda: service(False)
            ).props("dense outline no-caps data-testid=mcp-stop")
            ui.button(t("workspace.ai_test"), on_click=probe).props(
                "dense flat no-caps"
            )
        transport.on_value_change(update)
        update()
        with ui.expansion(m("instructions"), icon="help_outline").classes("w-full"):
            ui.label(m("local_note"))
            ui.label(m("tunnel"))
            for title, url in (
                (
                    "ChatGPT · Secure MCP Tunnel",
                    "https://developers.openai.com/api/docs/guides/secure-mcp-tunnels",
                ),
                (
                    "Claude Desktop",
                    "https://modelcontextprotocol.io/docs/develop/connect-local-servers",
                ),
                ("Codex", "https://developers.openai.com/codex/mcp/"),
                (
                    "MCP",
                    "https://modelcontextprotocol.io/specification/latest/basic/transports",
                ),
            ):
                ui.link(title, url, new_tab=True)
        clients = ui.column().classes("w-full gap-1")
        queue = ui.column().classes("w-full gap-1")
        with ui.expansion(m("audit"), icon="history").classes("w-full"):
            audit = ui.column().classes("w-full gap-1 text-sm")

        def review(i, c, draft):
            from dbvisual.app.workspace import current

            try:
                grant = registry.clients()[c]
                require(
                    grant.expires > time.time()
                    and registry.active(grant.transport)
                    and "propose" in grant.rights
                )
                grant.verify(state)
                plan = Proposal.model_validate(draft["plan"])
                tab = current()
                with tab.owner.client:
                    panel = tab.owner.assistant
                    panel.pick(grant.cid, plan.kind)
                    panel.open()
                    panel.thread.narrow(grant.fields)
                    panel.thread.receive(plan, True)
                    panel.thread.source = draft["schema"]
                    panel.render()
                registry.discard(i)
                refresh()
            except Exception:
                error.set_text(m("denied"))

        def revoke(key):
            registry.revoke(key)
            refresh()

        def discard(i):
            registry.discard(i)
            refresh()

        def refresh():
            for box in (clients, queue, audit):
                box.clear()
            known = registry.clients()
            profiles = state.store.list_connections() if known else []
            names = captions(profiles)
            targets = {
                (r["id"], r["resource_id"]): names[r["id"]]
                + " · "
                + r["resource_id"][:10]
                for r in profiles
            }

            def destination(grant):
                return targets.get((grant.cid, grant.resource), grant.resource[:10])

            with clients:
                ui.label(m("clients")).classes("font-semibold")
                for key, grant in known.items():
                    with ui.row().classes("w-full gap-1 items-center"):
                        ui.label(
                            f"{grant.client} · {grant.transport} · {destination(grant)} · {datetime.fromtimestamp(grant.expires):%Y-%m-%d %H:%M}"
                        )
                        ui.button(m("revoke"), on_click=lambda k=key: revoke(k)).props(
                            "flat dense no-caps color=negative"
                        )
                    ui.label(
                        " · ".join(
                            [*(str(m(r)) for r in sorted(grant.rights)), *grant.fields]
                        )
                    ).classes("text-xs")
            with queue:
                ui.label(m("inbox")).classes("font-semibold")
                for i, c, draft in registry.pending():
                    if c not in known:
                        continue
                    with ui.row().classes("items-center gap-1"):
                        ui.label(
                            f"{known[c].client} · {destination(known[c])} · {draft['plan']['kind']} · {draft['plan'].get('name', '')}"
                        )
                        ui.button(
                            t("workspace.ai_accept"),
                            on_click=lambda i=i, c=c, d=draft: review(i, c, d),
                        ).props("flat dense no-caps")
                        ui.button(
                            icon="delete_outline", on_click=lambda i=i: discard(i)
                        ).props("flat dense")
            with audit:
                for at, c, action, allowed in registry.recent():
                    ui.label(
                        f"{datetime.fromtimestamp(at):%Y-%m-%d %H:%M:%S} · {c[:8]} · {action} · "
                        + ("✓" if allowed else "×")
                    )

        def add_client():
            number = port.value if transport.value == "http" else None
            if transport.value == "http" and (
                not number or not 1024 <= number <= 65535
            ):
                error.set_text(m("denied"))
                port.run_method("focus")
                return
            error.set_text("")
            authorize(
                gateway, transport.value, int(number) if number else None, refresh
            )

        refresh()
        with ui.row():
            ui.button(
                m("add"),
                icon="person_add",
                on_click=add_client,
            ).props("dense no-caps data-testid=mcp-add")
            ui.button(icon="refresh", on_click=refresh).props("flat dense").tooltip(
                m("audit")
            )


def authorize(gateway, mode, port, refresh):
    state = gateway.state
    rows = {r["id"]: r for r in state.store.list_connections()}
    names = captions(rows.values())
    with ui.dialog() as dialog, ui.card().classes("w-[760px] max-w-full gap-2"):
        ui.label(f"AI & MCP · {mode}").classes("text-lg font-semibold")
        name = (
            ui.input(m("clients"))
            .classes("w-full")
            .props("dense outlined data-testid=mcp-client")
        )
        db = (
            ui.select(
                {k: names[k] + " · " + r["resource_id"][:10] for k, r in rows.items()},
                label=t("workspace.ai_none"),
            )
            .classes("w-full")
            .props("dense outlined data-testid=mcp-db")
        )
        targets = ui.column().classes("w-full gap-1")
        fields = {}
        objects = {}
        available = {}
        revision = 0
        loaded = None

        async def select():
            nonlocal available, objects, revision, loaded
            revision += 1
            request = revision
            loaded = None
            current = db.value
            message.set_text("")
            targets.clear()
            fields.clear()
            available = {}
            objects = {}
            try:
                row = rows[current]
                _, settings = open_identity(row, row["dialect"] == "postgresql")
                _, meta = await run.io_bound(
                    resolve_saved_engine,
                    row,
                    state.secrets,
                    session_settings=settings,
                    refresh=True,
                )
                if request != revision or current != db.value:
                    return
                available = available_fields(meta, state, current)
                objects = catalog(state, current, gateway.registry.base)
                with targets:
                    tables = (
                        ui.select(
                            sorted(available),
                            multiple=True,
                            with_input=True,
                            label=m("tables"),
                        )
                        .classes("w-full")
                        .props("dense outlined use-chips data-testid=mcp-tables")
                    )
                    columns = ui.column().classes("w-full gap-1")

                    def change():
                        columns.clear()
                        fields.clear()
                        with columns:
                            for key in tables.value or []:
                                fields[key] = (
                                    ui.select(
                                        available[key],
                                        label=key,
                                        multiple=True,
                                        with_input=True,
                                    )
                                    .classes("w-full")
                                    .props(
                                        "dense outlined use-chips data-testid=mcp-fields"
                                    )
                                )

                    tables.on_value_change(change)
                    choice = (
                        ui.select(
                            {
                                k: f"{kind} · {n} · {k[:12]}"
                                for k, (kind, n, _) in objects.items()
                            },
                            label=m("objects"),
                            multiple=True,
                            with_input=True,
                        )
                        .classes("w-full")
                        .props("dense outlined use-chips")
                    )
                    targets.selection = choice
                    loaded = current
            except Exception:
                if request == revision:
                    message.set_text(m("denied"))

        db.on_value_change(select)
        ui.label(m("permissions")).classes("font-semibold")
        with ui.row().classes("gap-1"):
            rights = {r: ui.checkbox(m(r)).props("dense") for r in get_args(Permission)}
        ui.label(m("risk")).classes("text-xs")
        with ui.row().classes("w-full"):
            limit = ui.number(
                m("limit"), min=1, max=500, precision=0, value=20
            ).classes("w-56")
            hours = ui.number(
                m("hours"), min=1, max=720, precision=0, value=24
            ).classes("w-48")
        message = ui.label().classes("text-negative")

        def issue():
            try:
                require(loaded is not None and loaded == db.value)
                selected = {
                    k: list(field.value) for k, field in fields.items() if field.value
                }
                shared = {
                    k: fingerprint(objects[k]) for k in targets.selection.value or []
                }
                permitted = {r for r, box in rights.items() if box.value}
                require(1 <= hours.value <= 720 and permitted and (selected or shared))
                grant = Grant.create(
                    rows[db.value],
                    client=name.value.strip(),
                    transport=mode,
                    fields=selected,
                    objects=shared,
                    rights=permitted,
                    limit=int(limit.value),
                    expires=int(time.time() + 3600 * hours.value),
                )
                grant.verify(state)
                _, token = gateway.registry.issue(grant)
            except Exception:
                message.set_text(m("denied"))
                return
            dialog.close()
            refresh()
            with (
                ui.context.client,
                ui.dialog() as result,
                ui.card().classes("w-[700px] max-w-full"),
            ):
                ui.label(m("token"))
                ui.code(
                    json.dumps(configuration(mode, port), indent=2), language="json"
                ).classes("w-full")
                ui.button(
                    m("copy"),
                    on_click=lambda: ui.run_javascript(
                        "navigator.clipboard.writeText(" + json.dumps(token) + ")"
                    ),
                )
                ui.button(t("analysis_view.close_bbfa77"), on_click=result.close).props(
                    "flat"
                )
            result.on("hide", lambda: ui.timer(0.2, result.delete, once=True))
            result.open()

        with ui.row():
            ui.button(m("add"), on_click=issue).props("data-testid=mcp-authorize")
            ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
    dialog.open()
