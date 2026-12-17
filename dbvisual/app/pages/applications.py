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
from dbvisual.app.shell import frame, navigate
from dbvisual.app.state import get_state
from dbvisual.i18n import t as tr

_KIND_ICONS = {
    "sheet": "grid_on",
    "form": "dynamic_form",
    "report": "insights",
    "master_detail": "account_tree",
}


@ui.page("/applications")
def applications_page(db: int = 0, app_id: int = 0) -> None:
    """List applications and their definitions with open / edit / delete actions."""
    state = get_state()

    with frame(active="/applications"):
        ui.label(tr("applications.applications_76c74b")).classes("text-2xl font-bold")
        ui.label(
            tr("applications.an_application_groups_related_sheets_forms_reports_3f40ef")
        ).classes("text-sm text-gray-600")
        from dbvisual.app.components.packages import actions, install_button
        install_button(state, lambda: refresh())
        container = ui.column().classes("w-full gap-3")

        def refresh() -> None:
            container.clear()
            apps = [a for a in state.store.list_applications() if not app_id or a["id"] == app_id]
            with container:
                if not apps:
                    ui.label(tr("applications.no_applications_yet_f62232")).classes(
                        "text-gray-500"
                    )
                    ui.link(
                        tr("applications.create_a_sheet_to_start_one_63ed21"), "/sheets"
                    )
                    return
                for app in apps:
                    _application_card(app)

        def _application_card(app: dict[str, Any]) -> None:
            from dbvisual.app.catalog import binding
            definitions = [d for d in state.store.list_definitions(app["id"])
                           if not db or binding(d).get("connection_id") == db]
            with ui.card().classes("w-full gap-2"):
                with ui.row().classes("w-full items-center justify-between"):
                    with ui.column().classes("gap-0"):
                        ui.label(app["name"]).classes("text-lg font-semibold")
                        ui.label(
                            tr(
                                "applications.len_definitions_definition_s_id_app_id_61eb21",
                                len_definitions=len(definitions),
                                app_id=app["id"],
                            )
                        ).classes("text-sm text-gray-500")
                    with ui.row().classes("gap-1") as app_actions:
                        app_actions.set_visibility(not db)
                        icon_button(
                            "edit",
                            tr(
                                "applications.rename_application_app_name_d6a05d",
                                app_name=app["name"],
                            ),
                            lambda app=app: _rename(app),
                            "flat size=sm",
                        )
                        icon_button(
                            "delete",
                            tr(
                                "applications.delete_application_app_name_2b32f6",
                                app_name=app["name"],
                            ),
                            lambda app=app, n=len(definitions): _delete(app, n),
                            "flat color=negative size=sm",
                        )
                from dbvisual.app.components.measures import applications_button
                with ui.row().classes("w-full items-center gap-2"):
                    applications_button(state, app["id"])
                    actions(state, app)
                    from dbvisual.app.components.automation import (
                        actions as automation_actions,
                    )
                    automation_actions(state, app["id"])
                    from dbvisual.app.ai.application_ui import review_button
                    review_button(state, app["id"])
                if not definitions:
                    ui.label(tr("applications.no_definitions_c7dc02")).classes(
                        "text-sm text-gray-500"
                    )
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
                                    tr("analysis_host.open_cf9b77"),
                                    icon="open_in_new",
                                    on_click=lambda d=d, route=route: navigate(
                                        f"{route}/{d['id']}"
                                    ),
                                ).props("outline size=sm")
                                icon_button(
                                    "data_object",
                                    tr(
                                        "applications.edit_the_definition_of_d_name_as_51fd78",
                                        d_name=d["name"],
                                    ),
                                    lambda d=d: edit_definition_json(d, refresh),
                                    "flat size=sm",
                                )
                            icon_button(
                                "edit",
                                tr("common.rename_d_name_45aec7", d_name=d["name"]),
                                lambda d=d: rename_definition_dialog(d, refresh),
                                "flat size=sm",
                            )
                            icon_button(
                                "delete",
                                tr("common.delete_d_name_024a78", d_name=d["name"]),
                                lambda d=d: confirm_delete_definition(d, refresh),
                                "flat color=negative size=sm",
                            )

        def _rename(app: dict[str, Any]) -> None:
            with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-3"):
                ui.label(tr("applications.rename_application_ae6a9e")).classes(
                    "text-lg font-semibold"
                )
                field = ui.input(
                    tr("analysis_view.name_709a23"), value=app["name"]
                ).classes("w-full")
                problem = (
                    ui.label("").props('role="status"').classes("text-sm text-red-700")
                )

                def apply() -> None:
                    name = (field.value or "").strip()
                    if not name:
                        problem.set_text(tr("common.enter_a_name_86c810"))
                        return
                    try:
                        state.store.update_application(app["id"], name=name)
                    except IntegrityError:
                        problem.set_text(
                            tr(
                                "applications.another_application_already_has_that_name_7269fa"
                            )
                        )
                        return
                    dialog.close()
                    refresh()

                with ui.row().classes("w-full justify-end gap-2"):
                    ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
                    ui.button(tr("common.save"), on_click=apply).props("color=primary")
            dialog.open()

        async def _delete(app: dict[str, Any], count: int) -> None:
            message = (
                tr("applications.5e03e3f3ca30", count=count)
                if count
                else tr("applications.8472bf62aacd")
            )
            if not await confirm(
                tr(
                    "applications.delete_application_app_name_3356e2",
                    app_name=app["name"],
                ),
                tr(
                    "applications.message_its_rest_token_stops_working_records_58f61c",
                    message=message,
                ),
                tr("applications.delete_application_62dfa2"),
            ):
                return
            delete_application(state, app["id"])
            refresh()

        refresh()
