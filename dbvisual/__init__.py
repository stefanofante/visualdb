"""dbvisual — local visual builder for forms, sheets and reports over existing DBs."""

import sys
from importlib.metadata import version
from pathlib import Path


def _app_version() -> str:
    # Editable installations can retain the metadata of an earlier checkout.
    if not getattr(sys, "frozen", False):
        project_file = Path(__file__).resolve().parents[1] / "pyproject.toml"
        if project_file.is_file():
            import tomllib

            with project_file.open("rb") as source:
                project = tomllib.load(source).get("project", {})
            if project.get("name") == "dbvisual" and project.get("version"):
                return project["version"]
    return version("dbvisual")


__version__ = _app_version()
