"""dbvisual entrypoint.

Run the monolithic NiceGUI application in desktop (native window) or web mode:

    python main.py --mode desktop     # default: native window
    python main.py --mode web         # browser UI on 127.0.0.1:8080

NiceGUI's native/reload machinery re-imports this module in a child process, so
the launch logic lives under an ``__main__`` / ``__mp_main__`` guard and
``multiprocessing.freeze_support()`` is called for frozen (packaged) builds.
"""

import multiprocessing
import os
import sys

if __name__ in {"__main__", "__mp_main__"}:
    multiprocessing.freeze_support()
    # A windowed Windows build has no console, and Uvicorn inspects both
    # streams. Keep errors readable anyway: send them to a log file in the user
    # data folder (the one shown in Settings), falling back to the null device.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        try:
            from dbvisual.app.app_settings import data_dir

            log_path = data_dir() / "dbvisual.log"
            if log_path.exists() and log_path.stat().st_size > 1_000_000:
                log_path.unlink()  # keep the file from growing without bound
            sys.stderr = open(log_path, "a", encoding="utf-8", buffering=1)
        except OSError:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
    from dbvisual.app.cli import main

    main()
