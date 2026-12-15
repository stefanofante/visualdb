"""Local publication, recipient preview, membership and service controls."""

from __future__ import annotations
import asyncio
from datetime import datetime
import json
import time

from nicegui import ui, run

from dbvisual.app.sharing import Workspace, definition, review, service
from dbvisual.app.state import get_state
from dbvisual.i18n import t


def label(key):
    return t("workspace.share_" + key)


def controls():
    state = get_state()
    owner = (
        service.workspace
        if service.workspace and service.workspace.state is state
        else Workspace(state)
    )
    with ui.card().classes("w-full max-w-3xl gap-2").props("data-testid=sharing"):
        ui.label(label("title")).classes("text-lg font-semibold")
        ui.label(label("scope")).classes("text-sm")
        ui.label(label("tls")).classes("text-sm")
        with ui.row().classes("w-full items-center"):
            host = ui.input("IPv4", value="127.0.0.1")
            port = ui.number(
                "HTTPS", value=8443, min=1024, max=65535, precision=0
            ).classes("w-36")
        cert = ui.input(label("cert")).classes("w-full")
        key = ui.input(label("pem")).classes("w-full")
        status = ui.label().props("role=status")

        def update():
            running = bool(
                service.workspace
                and service.workspace.running
                and service.server.started
            )
            status.set_text(service.url if running else t("workspace.mcp_off"))
            start.set_enabled(not running)
            stop.set_enabled(running)

        async def change(enabled):
            try:
                if enabled:
                    await run.io_bound(
                        service.start,
                        owner,
                        host.value.strip(),
                        int(port.value),
                        cert.value.strip(),
                        key.value.strip(),
                    )
                    for _ in range(50):
                        if service.server.started:
                            break
                        await asyncio.sleep(0.05)
                    if not service.server.started:
                        raise ValueError
                else:
                    await run.io_bound(service.stop)
                update()
            except Exception:
                update()
                status.set_text(label("tls"))

        with ui.row():
            start = ui.button(
                t("workspace.mcp_start"), icon="lock", on_click=lambda: change(True)
            ).props("dense no-caps")
            stop = ui.button(
                t("workspace.mcp_stop"), icon="stop", on_click=lambda: change(False)
            ).props("outline dense no-caps")
        update()
        members = ui.column().classes("w-full gap-1")
        with ui.expansion(t("workspace.mcp_audit")).classes("w-full"):
            history = ui.column().classes("text-sm gap-1")

        def revoke(ident):
            owner.revoke(ident)
            refresh()

        def refresh():
            members.clear()
            history.clear()
            with members:
                for ident, grant in owner.members().items():
                    with ui.row().classes("w-full items-center"):
                        ui.label(
                            f"{grant.workspace} · {grant.member} · {label(grant.role)} · {grant.definition} · {datetime.fromtimestamp(grant.expires):%Y-%m-%d %H:%M}"
                        )
                        ui.button(
                            t("workspace.mcp_revoke"),
                            on_click=lambda k=ident: revoke(k),
                        ).props("flat dense color=negative")
            with history:
                for at, actor, identifier, op, ok in owner.history():
                    ui.label(
                        f"{datetime.fromtimestamp(at):%Y-%m-%d %H:%M} · {actor} · {identifier[:8]} · {op} · "
                        + ("✓" if ok else "×")
                    )

        refresh()
        with ui.row():
            ui.button(
                label("publish"), icon="share", on_click=lambda: prepare(owner, refresh)
            ).props("no-caps data-testid=publish")
            ui.button(icon="refresh", on_click=refresh).props("flat")


def prepare(owner, refresh):
    options = {
        d["id"]: d["name"] + " · " + str(d["id"])
        for d in owner.state.store.list_definitions()
        if d["kind"] == "form"
    }
    with ui.dialog() as dialog, ui.card().classes("w-[700px] max-w-full gap-2"):
        ui.label(label("publish")).classes("font-semibold text-lg")
        with ui.row().classes("w-full"):
            project = ui.input(label("workspace"))
            member = ui.input(label("member"))
            role = ui.select(
                {k: label(k) for k in ("viewer", "editor", "designer")},
                value="viewer",
                label=label("role"),
            ).classes("w-40")
        form = ui.select(options, label=label("form"), with_input=True).classes(
            "w-full"
        )
        fields = (
            ui.select([], label=label("fields"), multiple=True)
            .props("use-chips")
            .classes("w-full")
        )
        edits = (
            ui.select([], label=label("editable"), multiple=True)
            .props("use-chips")
            .classes("w-full")
        )
        edits.bind_visibility_from(role, "value", backward=lambda v: v == "editor")
        with ui.row().classes("w-full items-center"):
            row = ui.select([], label=label("row")).classes("w-52")
            value = ui.input("=")
            hours = ui.number(
                t("workspace.mcp_hours"), min=1, max=720, precision=0, value=8
            ).classes("w-48")
        export = ui.checkbox(label("export"))
        error = ui.label().classes("text-negative")

        async def selected():
            did = form.value
            fields.set_options([], value=[])
            edits.set_options([], value=[])
            row.set_options([], value=None)
            try:
                *_, readable, writable = await run.io_bound(
                    definition, owner.state, did
                )
                if did != form.value:
                    return
                fields.set_options(readable)
                edits.set_options(writable)
                row.set_options(readable)
                error.set_text("")
            except Exception:
                error.set_text(label("scope"))

        form.on_value_change(selected)

        def preview():
            try:
                if not 1 <= hours.value <= 720:
                    raise ValueError
                grant = review(
                    owner.state,
                    form.value,
                    workspace=project.value.strip(),
                    member=member.value.strip(),
                    role=role.value,
                    fields=fields.value or [],
                    editable=edits.value or [] if role.value == "editor" else [],
                    row_field=row.value,
                    equals=value.value,
                    expires=int(time.time() + hours.value * 3600),
                    export=export.value,
                )
            except Exception:
                error.set_text(label("error"))
                return
            with ui.dialog() as confirm, ui.card().classes("w-[520px] max-w-full"):
                ui.label(t("designer.preview")).classes("text-lg font-semibold")
                ui.label(f"{grant.workspace} · {grant.member} · {label(grant.role)}")
                ui.label(f"{options[grant.definition]} · {grant.revision[:10]}")
                ui.label(f"{grant.row_field} = {grant.equals}")
                for name in grant.fields:
                    ui.label(
                        name
                        + " · "
                        + str(label("editable" if name in grant.editable else "viewer"))
                    )
                ui.label(
                    f"CSV {'✓' if grant.export else '×'} · {datetime.fromtimestamp(grant.expires):%Y-%m-%d %H:%M}"
                )

                def publish():
                    try:
                        _, token = owner.publish(grant)
                    except Exception:
                        error.set_text(label("error"))
                        confirm.close()
                        return
                    confirm.close()
                    dialog.close()
                    refresh()
                    with ui.context.client, ui.dialog() as issued, ui.card():
                        ui.label(label("key"))
                        ui.button(
                            t("workspace.mcp_copy"),
                            on_click=lambda: ui.run_javascript(
                                "navigator.clipboard.writeText("
                                + json.dumps(token)
                                + ")"
                            ),
                        )
                        ui.button(
                            t("analysis_view.close_bbfa77"), on_click=issued.close
                        ).props("flat")
                    issued.on("hide", lambda: ui.timer(0.2, issued.delete, once=True))
                    issued.open()

                ui.button(label("publish"), on_click=publish)
                ui.button(t("common.cancel"), on_click=confirm.close).props("flat")
            confirm.open()

        with ui.row():
            ui.button(t("designer.preview"), on_click=preview)
            ui.button(t("common.cancel"), on_click=dialog.close).props("flat")
    dialog.open()
