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
    try:
        os.chdir(profile)
        from editions.acustica.acustica import run
        run()
    except Exception as error:
        import traceback

        log = profile / "avvio.log"
        with log.open("a", encoding="utf-8") as stream:
            traceback.print_exc(file=stream)
        if os.name == "nt":
            import ctypes

            ctypes.windll.user32.MessageBoxW(
                None, f"{error}\n\nLog: {log}", "DBVisual ACUSTICA", 0x10
            )
        raise SystemExit(1) from error
