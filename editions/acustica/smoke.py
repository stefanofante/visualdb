"""Start the installed edition and wait for its native window to render."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from filelock import FileLock
from platformdirs import user_data_path

with tempfile.TemporaryDirectory() as work, ExitStack() as stack:
    marker = Path(work) / "native"
    env = dict(os.environ, DBVISUAL_NATIVE_TEST=str(marker))
    if os.name == "nt":
        profile = user_data_path("DBVisual-ACUSTICA", appauthor=False, ensure_exists=True)
        # Reproduce an upgrade while the legacy browser edition still owns its lock.
        stack.enter_context(FileLock(str(profile / "running.lock")))
        startup = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Programs')"],
            text=True,
        ).strip()
        link = Path(startup) / "DBVisual ACUSTICA" / "DBVisual ACUSTICA.lnk"
        if not link.is_file():
            raise FileNotFoundError(link)
        env["DBVISUAL_TEST_SHORTCUT"] = str(link)
        pid = int(subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "(Start-Process -FilePath $env:DBVISUAL_TEST_SHORTCUT -PassThru).Id"],
            env=env, text=True,
        ))
        stack.callback(subprocess.run, ["taskkill", "/T", "/F", "/PID", str(pid)], check=False)
    else:
        child = subprocess.Popen([sys.argv[1]], env=env)
        stack.callback(child.terminate)
    for _ in range(120):
        if marker.exists() and marker.read_text() == "54":
            print("Embedded native window displayed 26 forms and 28 reports")
            break
        time.sleep(1)
    else:
        if os.name == "nt" and (profile / "avvio.log").is_file():
            print((profile / "avvio.log").read_text(encoding="utf-8", errors="replace")[-5000:])
        raise TimeoutError("The installed native window did not display the acoustic catalogue")
