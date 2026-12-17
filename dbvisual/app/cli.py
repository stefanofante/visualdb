"""Console-script entrypoint (``dbvisual`` command).

Mirrors the top-level ``main.py`` launcher so the app can be started either with
``python main.py`` or via the installed ``dbvisual`` command.
"""

from __future__ import annotations

import argparse
import multiprocessing
import sys

from dbvisual.app.app_settings import get_startup_mode

# Kept in step with dbvisual.notebook.client.KERNEL_FLAG (not imported here so
# that a kernel starts without loading the notebook client).
_KERNEL_FLAG = "--notebook-kernel"


def main() -> None:
    """Parse CLI arguments and launch the app."""
    multiprocessing.freeze_support()
    if sys.argv[1:] == ["--mcp-stdio"]:
        from dbvisual.app.mcp_server import main as serve_mcp

        serve_mcp()
        return
    if len(sys.argv) > 1 and sys.argv[1] == _KERNEL_FLAG:
        # A packaged build starts itself to run notebook cells: become the
        # kernel instead of opening a second application.
        from dbvisual.notebook.kernel import main as kernel_main

        raise SystemExit(kernel_main(sys.argv[2:]))
    parser = argparse.ArgumentParser(
        prog="dbvisual", description="Local visual DB builder"
    )
    parser.add_argument(
        "--mode",
        choices=["desktop", "web"],
        default=None,
        help=(
            "Launch as a native desktop window or a local web app. "
            "Defaults to the mode saved in Settings (desktop if none)."
        ),
    )
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host.")
    parser.add_argument("database", nargs="?", help="Existing SQLite or DuckDB file to open.")
    parser.add_argument("--register-open-with", action="store_true",
                        help="Offer DBVisual in Open With without changing file defaults.")
    parser.add_argument("--port", type=int, default=None,
                        help="Bind port (desktop: a free port; web: 8080).")
    parser.add_argument(
        "--diagnostics",
        action="store_true",
        help=(
            "Write versions, drivers and folders to diagnostics.txt in the user "
            "data folder, print them, and exit without starting the app."
        ),
    )
    parser.add_argument("--runtime", type=int, help="Run an installed application without Designer routes.")
    args = parser.parse_args()
    if args.runtime is not None:
        from dbvisual.app.runtime import launch

        launch(args.runtime, args.port, (args.mode or get_startup_mode()) == "desktop")
        return
    from dbvisual.app.main import run
    if args.register_open_with:
        from dbvisual.app.file_associations import register_open_with

        register_open_with()
        return
    if args.diagnostics:
        from dbvisual.app.diagnostics import format_report, write_report

        # A windowed build has no console: the file is the reliable output.
        path = write_report()
        print(format_report())
        print(f"\nSaved to {path}")
        return
    # Read the saved preference only when no mode was given on the command line.
    run(mode=args.mode or get_startup_mode(), host=args.host, port=args.port,
        **({"database": args.database} if args.database else {}))


if __name__ in {"__main__", "__mp_main__"}:
    main()
