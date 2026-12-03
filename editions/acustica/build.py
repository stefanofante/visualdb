"""Prepare the release checkout and use the standard DBVisual desktop freezer."""
import json
from pathlib import Path
import subprocess
import sys

edition = Path(__file__).resolve().parent
repo = edition.parents[1]
subprocess.run(["git", "apply", "--ignore-space-change", str(edition / "desktop.patch")], cwd=repo, check=True)
for source in (edition / "locales").glob("*.json"):
    target = repo / "dbvisual/locales" / source.name
    catalog = json.loads(target.read_text(encoding="utf-8"))
    catalog.update(json.loads(source.read_text(encoding="utf-8")))
    target.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
subprocess.run([sys.executable, "scripts/build_desktop.py", "--acustica"], cwd=repo, check=True)
