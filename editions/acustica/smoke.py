"""Wait for the embedded native window to render the acoustic catalogue."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

with tempfile.TemporaryDirectory() as work:
    marker = Path(work) / "native"
    env = dict(os.environ, DBVISUAL_NATIVE_TEST=str(marker))
    child = subprocess.Popen([sys.argv[1]], env=env)
    try:
        for _ in range(120):
            if marker.exists() and marker.read_text() == "54":
                print("Embedded native window displayed 26 forms and 28 reports")
                break
            if child.poll() is not None:
                raise RuntimeError(f"Native process exited: {child.returncode}")
            time.sleep(1)
        else:
            raise TimeoutError("The native WebView bridge did not confirm the acoustic catalogue")
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(child.pid)], check=False)
        elif child.poll() is None:
            child.terminate()
