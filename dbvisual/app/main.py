"""Application bootstrap and launcher.

Imports the page modules (which register their ``@ui.page`` routes as a side
effect), wires up the shared state, and exposes :func:`run` to start NiceGUI in
either desktop (native window) or web (127.0.0.1) mode.
"""

from __future__ import annotations

import importlib.util
import os
import sys
from ipaddress import ip_address
from pathlib import Path
from typing import Literal

from nicegui import app, ui

from dbvisual.app import state as app_state
from dbvisual.app.pages import about as _about  # noqa: F401
from dbvisual.app.pages import analysis as _analysis  # noqa: F401

# Importing the page modules registers their routes with NiceGUI.
from dbvisual.app.pages import applications as _applications  # noqa: F401
from dbvisual.app.pages import connections as _connections  # noqa: F401
from dbvisual.app.pages import demo_workbooks as _demo_workbooks  # noqa: F401
from dbvisual.app.pages import forms as _forms  # noqa: F401
from dbvisual.app.pages import help as _help  # noqa: F401
from dbvisual.app.pages import master_detail as _master_detail  # noqa: F401
from dbvisual.app.pages import notebooks as _notebooks  # noqa: F401
from dbvisual.app.pages import reports as _reports  # noqa: F401
from dbvisual.app.pages import schema as _schema  # noqa: F401
from dbvisual.app.pages import settings as _settings  # noqa: F401
from dbvisual.app.pages import sheets as _sheets  # noqa: F401
from dbvisual.app.rest_api import router
from dbvisual.build_info import TITLE
from dbvisual.i18n import t as tr

app.include_router(router)

Mode = Literal["desktop", "web"]

# NiceGUI is limited to the 3.x series in pyproject.toml: with it ui.echart and
# ui.aggrid also render in the native window. See the README note if a blank
# page appears after an upgrade.


def bootstrap(
    db_path: str | Path | None = None,
    *,
    use_keyring: bool = True,
    data_dir: str | Path | None = None,
) -> None:
    """Initialise the shared app state (metadata store + secrets)."""
    from editions.acustica.acustica import install_math
    install_math()
    app_state.init_state(db_path, use_keyring=use_keyring, data_dir=data_dir)


def _flush_webhooks() -> None:
    """Give queued webhook notifications a moment to go out before exiting."""
    state = app_state.get_state()
    if state.webhooks is not None:
        state.webhooks.close()


def _end_analyses() -> None:
    """Stop every live analysis (timers, pending reads) before exiting."""
    from dbvisual.app.analysis.session import end_all

    end_all("DBVisual is closing.")
    from dbvisual.app.notebook_runtime import close_all

    close_all()  # no kernel process outlives the application


def run(
    mode: Mode = "desktop",
    host: str = "127.0.0.1",
    port: int | None = None,
    reload: bool = False,
    database: str | None = None,
) -> None:
    """Start the NiceGUI event loop.

    * ``desktop`` -> native window via pywebview.
    * ``web``     -> browser UI bound to ``host`` (default 127.0.0.1 only).
    """
    if host != "localhost" and not ip_address(host).is_loopback:
        raise ValueError(tr("main.dbvisual_requires_a_loopback_address_6eeaaa"))
    if mode == "desktop" and importlib.util.find_spec("webview") is None:
        print(
            "pywebview is not installed; starting DBVisual in web mode.",
            file=sys.stderr,
        )
        mode = "web"
    from dbvisual.app.localization import configure

    configure(mode)
    bootstrap()
    from dbvisual.app.workspace import launch
    launch(database, mode == "desktop")
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    if not any(m.cls is TrustedHostMiddleware for m in app.user_middleware):
        app.add_middleware(
            TrustedHostMiddleware,
            allowed_hosts=["127.0.0.1", "localhost", "[::1]"],
            www_redirect=False,
        )
    if hasattr(app, "on_startup"):
        from dbvisual.app.automation import Runner

        current = app_state.get_state()
        current.tasks = Runner(current)
        app.on_startup(current.tasks.start)
        app.on_shutdown(current.tasks.close)
    app.on_shutdown(_flush_webhooks)
    app.on_shutdown(_end_analyses)
    common = {
        "title": TITLE,
        "reload": reload,
    }
    if mode == "desktop":
        ui.run(native=True, host=host, port=port, **common)
    else:
        ui.run(
            host=host,
            port=port if port is not None else 8080,
            show=os.environ.get("DBVISUAL_NO_BROWSER") != "1",
            **common,
        )
