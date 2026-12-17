"""Dialogs and list widgets shared by the sheet, form, report and master-detail pages.

Three behaviours live here so every page gets them the same way:

* destructive actions ask for confirmation and say what else is removed;
* a new definition is validated and stored together with its application;
* the list of saved definitions offers the same Open / Rename / Delete actions.
"""

from __future__ import annotations

from dbvisual.i18n import join_text

from dbvisual.i18n import t as tr

import json

from collections.abc import Callable
from typing import Any

from nicegui import ui
from sqlalchemy.exc import IntegrityError

from dbvisual.app.definitions import (
    KIND_LABELS,
    KIND_ROUTES,
    DefinitionError,
    delete_definition,
    dependents,
    validated_json,
)
from dbvisual.app.state import get_state

DEFAULT_APPLICATION = "Default"


def data_tag(element, name: str, value):
    """Set a data attribute without parsing database identifiers as property syntax."""
    element._props[name] = value
    return element


def apply_grid_view(
    grid: ui.aggrid,
    column_filters: dict[str, Any],
    sort: list[dict[str, Any]],
    id_field: str,
    selected_ids: list[Any],
) -> None:
    """Set the column filters, the sort order and the selection of a grid.

    Used when a saved analysis is reopened with the view it was saved with. The
    grid reports each change back through its ordinary events, so whatever
    mirrors the grid's view (the live analysis) follows without special cases.
    """
    grid.run_grid_method("setFilterModel", column_filters or None)
    state = [
        {"colId": rule["colId"], "sort": rule["sort"], "sortIndex": index}
        for index, rule in enumerate(sort)
        if rule.get("sort") in ("asc", "desc") and rule.get("colId")
    ]
    grid.run_grid_method(
        "applyColumnState", {"state": state, "defaultState": {"sort": None}}
    )
    ui.run_javascript(
        f"""
        const api = getElement({grid.id}).api;
        const wanted = new Set({json.dumps(selected_ids)});
        api.forEachNode(node => node.setSelected(
            node.data !== undefined && wanted.has(node.data[{json.dumps(id_field)}])));
        """
    )


def icon_button(icon: str, label: str, on_click: Any, props: str = "flat") -> ui.button:
    """An icon-only button with a tooltip and the same text for screen readers."""
    button = ui.button(icon=icon, on_click=on_click).props(props)
    button._props["aria-label"] = label
    button.tooltip(label)
    return button


async def confirm(
    title: str, message: str, action: str, *, danger: bool = True
) -> bool:
    """Ask the user to confirm; ``Cancel`` has the focus and Escape cancels."""
    with ui.dialog() as dialog, ui.card().classes("w-[460px] max-w-full gap-3"):
        ui.label(title).classes("text-lg font-semibold")
        ui.label(message).classes("whitespace-pre-line")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.cancel"), on_click=lambda: dialog.submit(False)).props(
                "flat autofocus"
            )
            ui.button(action, on_click=lambda: dialog.submit(True)).props(
                "color=negative" if danger else "color=primary"
            ).mark("confirm-action")
    confirmed = await dialog
    dialog.delete()
    return bool(confirmed)


async def confirm_discard() -> bool:
    """The one question asked wherever an action would drop unsaved edits.

    Leaving a page, moving to another record or page, changing the filters and
    opening a settings dialog all end here, so every editor behaves the same.
    """
    return await confirm(
        tr("common.discard_unsaved_changes_e9f817"),
        tr("common.there_are_changes_that_were_not_saved_bf4a56"),
        tr("analysis_host.discard_changes_fa8fc0"),
    )


async def confirm_delete_definition(
    definition: dict[str, Any], on_done: Callable[[], None]
) -> None:
    """Delete a definition after naming it and what is removed with it."""
    state = get_state()
    views, hooks = dependents(state.store, definition["id"])
    kind = KIND_LABELS.get(definition["kind"], definition["kind"])
    lines = [tr("common.49fe7cad2c87", kind=kind)]
    if views:
        lines.append(tr("common.cf243142658b", views=views))
    if hooks:
        lines.append(tr("common.d61aa6a7fe76", hooks=hooks))
    lines.append(tr("common.ad25261d32e5"))
    if not await confirm(
        tr(
            "common.delete_kind_definition_name_464576",
            kind=kind,
            definition_name=definition["name"],
        ),
        join_text("\n", lines),
        tr("analysis_host.delete_f6fdbe"),
    ):
        return
    delete_definition(state, definition["id"])
    on_done()


def rename_definition_dialog(
    definition: dict[str, Any], on_done: Callable[[], None]
) -> None:
    """Rename a definition; names are unique within its application."""
    state = get_state()
    with ui.dialog() as dialog, ui.card().classes("w-96 max-w-full gap-3"):
        ui.label(tr("common.rename_d3f4cb")).classes("text-lg font-semibold")
        field = ui.input(
            tr("analysis_view.name_709a23"), value=definition["name"]
        ).classes("w-full")
        problem = ui.label("").props('role="status"').classes("text-sm text-red-700")

        def apply() -> None:
            name = (field.value or "").strip()
            if not name:
                problem.set_text(tr("common.enter_a_name_86c810"))
                return
            try:
                state.store.update_definition(definition["id"], name=name)
            except IntegrityError:
                problem.set_text(tr("common.that_name_is_already_used_in_this_66da36"))
                return
            dialog.close()
            on_done()

        with ui.row().classes("w-full justify-end gap-2"):
            ui.button(tr("common.cancel"), on_click=dialog.close).props("flat")
            ui.button(tr("common.save"), on_click=apply).props("color=primary")
    dialog.open()


def definition_list(kind: str, empty_text: str) -> Callable[[], None]:
    """Render the saved definitions of ``kind`` and return a refresh function."""
    from dbvisual.app.workspace import navigate, active_id, refresh as update_tree
    from dbvisual.app.catalog import binding
    state = get_state()
    route = KIND_ROUTES[kind]
    container = ui.column().classes("w-full gap-2")

    def refresh() -> None:
        container.clear()
        with container:
            cid = active_id()
            update_tree()
        from dbvisual.demo.workbook_samples import SAMPLES, application_name
        from editions.acustica.localization import label

        demo_names = {application_name(book) for book in SAMPLES.values()}
        apps = {a["id"]: a["name"] for a in state.store.list_applications()}
        items = [d for d in state.store.list_definitions() if d["kind"] == kind
                 and (not cid or binding(d).get("connection_id") == cid)]
        with container:
            if not items:
                ui.label(empty_text).classes("text-gray-500")
                return
            for d in items:
                with (
                    ui.card().classes("w-full"),
                    ui.row().classes("w-full items-center justify-between"),
                ):
                    with ui.column().classes("gap-0"):
                        name = d["name"]
                        if apps.get(d["app_id"]) in demo_names:
                            prefix = "Sheet · " if name.startswith("Sheet · ") else ""
                            name = prefix + str(label(name.removeprefix(prefix)))
                        ui.label(name).classes("font-semibold")
                        ui.label(apps.get(d["app_id"], "—")).classes(
                            "text-sm text-gray-500"
                        )
                    with ui.row().classes("gap-1"):
                        ui.button(
                            tr("analysis_host.open_cf9b77"),
                            icon="open_in_new",
                            on_click=lambda d=d: navigate(f"{route}/{d['id']}"),
                        ).props("outline size=sm")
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
                        ).mark("delete-definition")

    refresh()
    return refresh


def application_inputs() -> tuple[ui.select, ui.input]:
    """The two application controls of every "New ..." dialog."""
    apps = get_state().store.list_applications()
    select = ui.select(
        {a["id"]: a["name"] for a in apps},
        label=tr("common.application_b291be"),
        value=apps[0]["id"] if apps else None,
    ).classes("w-full")
    new_name = ui.input(
        tr("help.5f0fabf64415"),
        placeholder=None
        if apps
        else tr("common.1bd004849d2f", DEFAULT_APPLICATION=DEFAULT_APPLICATION),
    ).classes("w-full")
    return select, new_name


def save_new_definition(
    select: ui.select | None,
    new_name: ui.input | None,
    kind: str,
    name: str,
    model: Any,
) -> str | None:
    """Validate and store a new definition; return an error text or ``None``.

    The application is the typed new name, else the selected one, else
    ``Default``. It is created, if needed, in the same transaction as the
    definition, and only after the specification passed its checks.
    """
    store = get_state().store
    name = (name or "").strip()
    if not name:
        return "Enter a name."
    typed = ((new_name.value if new_name else "") or "").strip()
    chosen = select.value if select is not None else None
    application: int | str = typed or (
        int(chosen) if chosen is not None else DEFAULT_APPLICATION
    )
    try:
        spec_json = validated_json(kind, model.model_dump(mode="json"), store)
        store.create_definition_in(application, kind, name, spec_json)
    except DefinitionError as exc:
        return str(exc)
    except IntegrityError:
        return tr("common.6d19e1d8391d")
    return None
