"""Build identity available in both source and frozen installations."""

import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from dbvisual import __version__

TITLE = f"DBVisual {__version__}"


@lru_cache(maxsize=1)
def revision():
    embedded = Path(__file__).with_name("build-revision.txt")
    if embedded.is_file():
        return embedded.read_text(encoding="utf-8").strip()
    root = Path(__file__).resolve().parents[1]
    if not getattr(sys, "frozen", False) and (root / ".git").exists():
        try:
            return (
                subprocess.check_output(
                    ["git", "rev-parse", "--short=12", "HEAD"],
                    cwd=root,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                .decode()
                .strip()
            )
        except (OSError, subprocess.SubprocessError):
            pass
    return ""
