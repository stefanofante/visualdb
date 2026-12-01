"""Applications page: every application with the definitions it groups.

An application is a named group of sheets, forms, reports and master-detail
definitions. It is also the unit a REST token gives access to. Applications are
created from the "New ..." dialogs; this page is where they are reviewed,
renamed and removed, and where a definition's JSON can be edited.
"""

from __future__ import annotations

from typing import Any

from nicegui import ui
from sqlalchemy.exc import IntegrityError

from dbvisual.app.components.common import (
    confirm,
    confirm_delete_definition,
    icon_button,
    rename_definition_dialog,
)
from dbvisual.app.components.definition_json import edit_definition_json
from dbvisual.app.definitions import KIND_LABELS, KIND_ROUTES, delete_application
from dbvisual.app.shell import frame
from dbvisual.app.state import get_state

_KIND_ICONS = {
    "sheet": "grid_on",
    "form": "dynamic_form",
    "report": "insights",
    "master_detail": "account_tree",
}


@ui.page("/applications")
def applications_page() -> None:
    """List applications and their definitions with open / edit / delete actions."""
    state = get_state()

    with frame(active="/applications"):
        ui.label("Applications").classes("text-2xl font-bold")
        ui.label(
            "An application groups related sheets, forms, reports and master-detail "
            "definitions. Create them from the New dialogs of those pages."
        ).classes("text-sm text-gray-600")
        container = ui.column().classes("w-full gap-3")

        def refresh() -> None:
            container.clear()
            apps = state.store.list_applications()
            with container:
                if not apps:
                    ui.label("No applications yet.").classes("text-gray-500")
                    ui.link("Create a sheet to start one", "/sheets")
                    return
                for app in apps:
                    _application_card(app)

        def _application_card(app: dict[str, Any]) -> None:
            definitions = state.store.list_definitions(app["id"])
            with ui.card().classes("w-full gap-2"):
                with ui.row().classes("w-full items-center justify-between"):
                    with ui.column().classes("gap-0"):
                        ui.label(app["name"]).classes("text-lg font-semibold")
                        ui.label(
                            f"{len(definitions)} definition(s) · ID {app['id']}"
                        ).classes("text-sm text-gray-500")
                    with ui.row().classes("gap-1"):
                        icon_button(
                            "edit",
                            f"Rename application {app['name']}",
                            lambda app=app: _rename(app),
                            "flat size=sm",
                        )
                        icon_button(
                            "delete",
                            f"Delete application {app['name']}",
                            lambda app=app, n=len(definitions): _delete(app, n),
                            "flat color=negative size=sm",
                        )
                if not definitions:
                    ui.label("No definitions.").classes("text-sm text-gray-500")
                for d in definitions:
                    with ui.row().classes("w-full items-center justify-between"):
                        with ui.row().classes("items-center gap-2"):
                            ui.icon(_KIND_ICONS.get(d["kind"], "description")).props(
                                'aria-hidden="true"'
                            )
                            ui.label(d["name"])
                            ui.label(KIND_LABELS.get(d["kind"], d["kind"])).classes(
                                "text-sm text-gray-500"
                            )
                        with ui.row().classes("gap-1"):
                            route = KIND_ROUTES.get(d["kind"])
                            if route:
                                ui.button(
                                    "Open",
                                    icon="open_in_new",
                                    on_click=lambda d=d, route=route: ui.navigate.to(
                                        f"{route}/{d['id']}"
                                    ),
                                ).props("outline size=sm")
                                icon_button(
                                    "data_object",
                                    f"Edit the definition of {d['name']} as JSON",
                                    lambda d=d: edit_definition_json(d, refresh),
                                    "flat size=sm",
                                )
                            icon_button(
                                "edit",
                                f"Rename {d['name']}",
                                lambda d=d: rename_definition_dialog(d, refresh),
                                "flat size=sm",
                            )
                            icon_button(
                                "delete",
                                f"Delete {d['name']}",
                                lambda d=d: confirm_delete_definition(d, refresh),
                                "flat color=negative size=sm",
                            )

        def _rename(app: dict[str, Any]) -> None:
            with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-3"):
                ui.label("Rename application").classes("text-lg font-semibold")
                field = ui.input("Name", value=app["name"]).classes("w-full")
                problem = (
                    ui.label("").props('role="status"').classes("text-sm text-red-700")
                )

                def apply() -> None:
                    name = (field.value or "").strip()
                    if not name:
                        problem.set_text("Enter a name.")
                        return
                    try:
                        state.store.update_application(app["id"], name=name)
                    except IntegrityError:
                        problem.set_text("Another application already has that name.")
                        return
                    dialog.close()
                    refresh()

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button("Cancel", on_click=dialog.close).props("flat")
                    ui.button("Save", on_click=apply).props("color=primary")
            dialog.open()

        async def _delete(app: dict[str, Any], count: int) -> None:
            message = (
                f"Its {count} definition(s), with their saved views and webhooks, "
                "are deleted too."
                if count
                else "It contains no definitions."
            )
            if not await confirm(
                f"Delete application “{app['name']}”?",
                f"{message} Its REST token stops working. Records in your "
                "databases stay. This cannot be undone.",
                "Delete application",
            ):
                return
            delete_application(state, app["id"])
            refresh()

        refresh()
