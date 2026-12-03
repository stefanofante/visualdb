"""About page: app info, description, author, credits, license and links."""

from __future__ import annotations

from dbvisual.i18n import t as tr

from nicegui import ui

from dbvisual import __version__
from dbvisual.build_info import TITLE, revision
from dbvisual.app.diagnostics import collect, format_report
from dbvisual.app.shell import frame

_SITE_URL = "https://www.stline.it"
_WIKI_URL = "https://www.stline.it/wiki/visualdb/"
_REPO_URL = "https://github.com/stefanofante/visualdb"

# (name, purpose, url) for the third-party libraries the app is built on.
_CREDITS: list[tuple[str, str, str]] = [
    ("NiceGUI", "user interface", "https://nicegui.io/"),
    ("SQLAlchemy", "database engine (Core 2.0)", "https://www.sqlalchemy.org/"),
    ("Pydantic", "query-spec models", "https://docs.pydantic.dev/"),
    ("keyring", "OS secret storage", "https://github.com/jaraco/keyring"),
    ("cryptography", "encrypted secrets fallback", "https://cryptography.io/"),
    ("platformdirs", "user data locations", "https://github.com/tox-dev/platformdirs"),
    ("openpyxl", "Excel snapshots", "https://openpyxl.readthedocs.io/"),
]


@ui.page("/about")
def about_page() -> None:
    """Render the About page with description, author, credits, license and links."""
    with frame(active="/about"):
        ui.label(TITLE).classes("text-2xl font-bold")
        if revision():
            ui.label(
                tr("about.build_revision_revision_f5cb9a", revision=revision())
            ).classes("text-xs")

        # --- description ---------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("about.what_it_does_ca032b")).classes("text-lg font-semibold")
            ui.label(
                tr("about.dbvisual_is_a_local_self_contained_visual_7d9817")
            ).classes("text-sm text-gray-600")
            ui.label(
                tr("about.supports_postgresql_mysql_mariadb_sql_server_oracle_8b19ef")
            ).classes("text-sm text-gray-600")
            ui.label(tr("about.version_version_7a4a5b", version=__version__)).classes(
                "text-xs text-gray-500"
            )

        # --- author & license ----------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("about.author_and_license_a3a3d3")).classes(
                "text-lg font-semibold"
            )
            with ui.row().classes("items-center gap-2"):
                ui.icon("person")
                ui.label(tr("about.author_stefano_fante_st_line_a97f3c")).classes(
                    "text-sm"
                )
            with ui.row().classes("items-center gap-2"):
                ui.icon("balance")
                ui.label(
                    tr("about.released_under_the_mit_license_copyright_c_ea4c42")
                ).classes("text-sm")

        # --- credits -------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("about.credits_bfac50")).classes("text-lg font-semibold")
            ui.label(
                tr("about.built_on_open_source_software_with_thanks_e8945d")
            ).classes("text-sm text-gray-600")
            for name, purpose, url in _CREDITS:
                with ui.row().classes("items-center gap-2"):
                    ui.icon("check").classes("text-gray-400")
                    ui.link(name, url, new_tab=True)
                    ui.label(f"- {purpose}").classes("text-sm text-gray-500")

        # --- links ---------------------------------------------------------
        with ui.card().classes("w-full max-w-3xl gap-3"):
            ui.label(tr("about.links_014bcd")).classes("text-lg font-semibold")
            with ui.row().classes("items-center gap-2"):
                ui.icon("public")
                ui.link(
                    tr("about.st_line_www_stline_it_0edce3"), _SITE_URL, new_tab=True
                )
            with ui.row().classes("items-center gap-2"):
                ui.icon("menu_book")
                ui.link(
                    tr("about.user_manual_online_wiki_091da7"), _WIKI_URL, new_tab=True
                )
            with ui.row().classes("items-center gap-2"):
                ui.icon("code")
                ui.link(
                    tr("about.source_code_on_github_b82f92"), _REPO_URL, new_tab=True
                )

        with ui.card().classes("w-full max-w-3xl gap-2"):
            ui.label(tr("about.diagnostics_3af227")).classes("text-lg font-semibold")
            ui.label(
                tr("about.versions_database_drivers_and_folders_of_this_c99c6c")
            ).classes("text-sm text-gray-600")
            with ui.expansion(
                tr("about.show_details_42c9c9"), icon="fact_check"
            ).classes("w-full"):
                facts = collect()
                with ui.grid(columns=2).classes("w-full gap-x-4 gap-y-1"):
                    for label, value in facts.items():
                        ui.label(label).classes("text-sm text-gray-600")
                        ui.label(value).classes("text-sm break-all")

            async def copy_report() -> None:
                ui.clipboard.write(format_report(facts))
                ui.notify(
                    tr("about.diagnostics_copied_to_the_clipboard_c16c4f"),
                    type="positive",
                )

            with ui.row().classes("gap-2"):
                ui.button(
                    tr("about.copy_af74f7"), icon="content_copy", on_click=copy_report
                ).props("outline size=sm")
                ui.button(
                    tr("about.save_as_text_8e3909"),
                    icon="download",
                    on_click=lambda: ui.download(
                        format_report(facts).encode("utf-8"), "dbvisual-diagnostics.txt"
                    ),
                ).props("outline size=sm")

        ui.label(tr("about.2026_stefano_fante_st_line_7e8200")).classes(
            "text-xs text-gray-400"
        )
