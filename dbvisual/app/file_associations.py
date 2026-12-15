"""Opt-in Open With handlers. Do not write defaults or user choices."""

import os
import shlex
import subprocess
import sys
from pathlib import Path


def register_open_with():
    command = [sys.executable]
    if not getattr(sys, "frozen", False):
        command.extend(["-m", "dbvisual.app.cli"])
    command.extend(["--mode", "desktop", "--"])
    if sys.platform == "win32":
        import winreg

        # Explorer offers this handler as an alternative. Never write the
        # default value on an extension or any FileExts/UserChoice key.
        root = r"Software\Classes\Applications\DBVisual.exe"
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER, root + r"\shell\open\command"
        ) as key:
            try:
                winreg.QueryValueEx(key, "")
            except FileNotFoundError:
                winreg.SetValueEx(
                    key,
                    "",
                    0,
                    winreg.REG_SZ,
                    subprocess.list2cmdline(command) + ' "%1"',
                )
        with winreg.CreateKey(
            winreg.HKEY_CURRENT_USER, root + r"\SupportedTypes"
        ) as key:
            for extension in (".db", ".sqlite", ".sqlite3", ".db3", ".duckdb", ".ddb"):
                try:
                    winreg.QueryValueEx(key, extension)
                except FileNotFoundError:
                    winreg.SetValueEx(key, extension, 0, winreg.REG_SZ, "")
        return
    if sys.platform == "darwin":
        # Finder sends open-documents Apple events, not command line args.
        folder = Path.home() / "Applications"
        folder.mkdir(exist_ok=True)
        target = folder / "Open with DBVisual.app"
        if os.path.lexists(target):
            raise FileExistsError(target)
        invocation = shlex.join(command).replace("\\", "\\\\").replace('"', '\\"')
        script = f'''on open itemsToOpen
            repeat with itemToOpen in itemsToOpen
                do shell script "{invocation} " & quoted form of POSIX path of itemToOpen & " >/dev/null 2>&1 &"
            end repeat
        end open'''
        subprocess.run(
            ["/usr/bin/osacompile", "-o", str(target), "-e", script], check=True
        )
        return
    raise SystemExit("Open With registration is available on Windows and macOS.")
