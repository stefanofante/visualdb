import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts.download_installers import select_installers


class InstallerNamesTest(unittest.TestCase):
    def test_build_and_download_agree_for_a_release_candidate(self):
        script = (
            Path(__file__).resolve().parents[1] / "scripts" / "download_installers.py"
        )
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scripts = root / "scripts"
            scripts.mkdir()
            checkout_script = scripts / script.name
            checkout_script.write_bytes(script.read_bytes())
            (root / "pyproject.toml").write_text('[project]\nversion = "1.2.3.4rc2"\n')
            names = [
                subprocess.check_output(
                    [sys.executable, str(checkout_script), "--print-name", platform],
                    text=True,
                ).strip()
                for platform in ("windows", "macos")
            ]
        self.assertEqual(
            names,
            [
                "DBVisual-1.2.3.4-rc.2-Windows-x64-Setup.exe",
                "DBVisual-1.2.3.4-rc.2-macOS-arm64.dmg",
            ],
        )
        self.assertEqual(names, select_installers("1.2.3.4-rc.2", set(names)))

    def test_only_historical_releases_accept_unversioned_names(self):
        legacy = {"DBVisual-Windows-x64-Setup.exe", "DBVisual-macOS-arm64.dmg"}
        self.assertEqual(set(select_installers("1.2.2.0", legacy)), legacy)
        expected = {
            "DBVisual-1.2.3.4-Windows-x64-Setup.exe",
            "DBVisual-1.2.3.4-macOS-arm64.dmg",
        }
        self.assertEqual(set(select_installers("1.2.3.4", legacy | expected)), expected)
        with self.assertRaises(SystemExit):
            select_installers("1.2.3.4", legacy | {"DBVisual-1.2.3.3-macOS-arm64.dmg"})
