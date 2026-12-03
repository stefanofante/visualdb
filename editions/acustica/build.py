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
sys.path.insert(0, str(repo))
from acustica import GROUPS
from workbooks import BOOKS, materialize
seeds = edition / "seeds"
seeds.mkdir(exist_ok=True)
for book in BOOKS:
    target = seeds / (book.key + ".sqlite")
    target.unlink(missing_ok=True)
    materialize(book, GROUPS, edition/"ACUSTICA.sqlite", target, edition/"workbook-data"/(book.key+".json.gz"))
subprocess.run([sys.executable, "scripts/build_desktop.py", "--acustica"], cwd=repo, check=True)
