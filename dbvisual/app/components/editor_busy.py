"""Run editor database work without accepting edits or blocking the event loop."""

from contextlib import contextmanager

from nicegui import run, ui
from nicegui.elements.mixins.disableable_element import DisableableElement


@contextmanager
def disabled_controls():
    elements = list(ui.context.client.elements.values())
    controls = [e for e in elements if isinstance(e, DisableableElement) and e.enabled]
    grids = [(e, e.options.get("readOnlyEdit", False)) for e in elements if isinstance(e, ui.aggrid)]
    for control in controls:
        control.disable()
    for grid, _ in grids:
        grid.options["readOnlyEdit"] = True
        grid.props("inert")
        grid.update()
    try:
        yield
    finally:
        for control in controls:
            if not control.is_deleted:
                control.enable()
        for grid, readonly in grids:
            if not grid.is_deleted:
                grid.options["readOnlyEdit"] = readonly
                grid.props(remove="inert")
                grid.update()


async def editor_io(callback, *args, **kwargs):
    with disabled_controls():
        return await run.io_bound(callback, *args, **kwargs)
