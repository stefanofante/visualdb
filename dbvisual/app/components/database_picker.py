"""Select an existing database on the machine running DBVisual."""

from pathlib import Path

from nicegui import app, run, ui
from platformdirs import user_documents_path

_FILTERS = {
    "sqlite": "SQLite databases (*.db;*.sqlite;*.sqlite3;*.db3)",
    "sqlcipher": "SQLite databases (*.db;*.sqlite;*.sqlite3;*.db3)",
    "duckdb": "DuckDB databases (*.duckdb;*.ddb;*.db)",
}


def _entries(folder: Path) -> dict[str, str]:
    folders, files = [], []
    for path in folder.iterdir():
        if path.is_dir():
            folders.append(path.name)
        elif path.is_file():
            files.append(path.name)
    return {
        **{name: f"{name}/" for name in sorted(folders, key=str.casefold)},
        **{name: name for name in sorted(files, key=str.casefold)},
    }


async def _browse_local_folder(start: Path) -> str | None:
    """The loopback web UI selects the original file, without uploading a copy."""
    current = start
    with ui.dialog() as dialog, ui.card().classes("w-[520px] max-w-full"):
        ui.label("Open database file").classes("text-lg font-semibold")
        with ui.row().classes("items-center w-full"):
            location = ui.input("Folder", value=str(start)).classes("min-w-0 flex-1")
            go = ui.button("Go", on_click=lambda: load(Path(location.value)))
            up = ui.button(
                "Up", icon="arrow_upward", on_click=lambda: load(current.parent)
            )
        choice = ui.select({}, label="Folders and files", with_input=True).classes(
            "w-full"
        )
        message = ui.label().props('role="status"').classes("text-sm")

        async def load(folder: Path) -> None:
            nonlocal current
            go.disable()
            up.disable()
            choice.disable()
            open_button.disable()
            try:
                folder = current / folder.expanduser()
                options = await run.io_bound(_entries, folder)
            except (OSError, RuntimeError, ValueError) as exc:
                message.set_text(f"Cannot open this folder: {exc}")
                location.set_value(str(current))
            else:
                current = folder
                location.set_value(str(current))
                choice.set_options(options, value=None)
                message.set_text("" if options else "This folder is empty.")
            finally:
                go.enable()
                up.set_enabled(current != current.parent)
                choice.enable()
                open_button.set_enabled(choice.value is not None)

        async def select() -> None:
            if choice.value is None:
                return
            path = current / choice.value
            if path.is_dir():
                await load(path)
            elif path.is_file():
                dialog.submit(str(path))
            else:
                await load(current)
                message.set_text("That item is no longer available.")

        with ui.row().classes("w-full justify-end"):
            ui.button("Cancel", on_click=dialog.close).props("flat")
            open_button = ui.button("Open", on_click=select)
        choice.on_value_change(lambda e: open_button.set_enabled(e.value is not None))
        location.on(
            "keydown.enter",
            lambda: go.enabled and load(Path(location.value)),
        )
        dialog.on("hide", dialog.delete)
    await load(start)
    return await dialog


async def choose_database_file(dialect: str, previous: str) -> str | None:
    start = user_documents_path()
    if previous:
        path = Path(previous).expanduser()
        if path.is_absolute():
            start = path if path.is_dir() else path.parent
    if not start.is_dir():
        start = Path.home()
    window = app.native.main_window
    if window is None:
        return await _browse_local_folder(start)
    # OPEN and single selection are the native window's defaults.
    selected = await window.create_file_dialog(
        directory=str(start), file_types=(_FILTERS[dialect], "All files (*.*)")
    )
    if not selected:
        return None
    return selected if isinstance(selected, str) else selected[0]
