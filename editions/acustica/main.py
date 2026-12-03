import multiprocessing
import os
import sys

if __name__ in {"__main__", "__mp_main__"}:
    multiprocessing.freeze_support()
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
    from platformdirs import user_data_path
    profile = user_data_path("DBVisual-ACUSTICA", appauthor=False, ensure_exists=True)
    if sys.stderr is None:
        sys.stderr = open(profile / "avvio.log", "a", encoding="utf-8", buffering=1)
    from acustica import run
    run()
