"""CI exercises supported Python versions against real database services."""

from pathlib import Path
import re

import yaml


ROOT = next(parent for parent in Path(__file__).resolve().parents if (parent / ".github/workflows").is_dir())


def test_linux_ci_covers_python_and_server_databases():
    workflow = yaml.safe_load((ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8"))
    jobs = list(workflow["jobs"].values())
    linux = next(job for job in jobs if job["runs-on"] == "ubuntu-latest")
    assert set(linux["strategy"]["matrix"]["python"]) == {"3.11", "3.13"}
    assert set(linux["services"]) == {"postgres", "mysql"}
    assert "DBVISUAL_TEST_POSTGRES_URL" in linux["env"]
    assert "DBVISUAL_TEST_MYSQL_URL" in linux["env"]
    commands = "\n".join(step.get("run", "") for step in linux["steps"])
    assert "python -m pytest -q" in commands
    assert "ruff check dbvisual --select E9,F" in commands
    assert "mypy" not in commands


def test_every_external_action_is_pinned_to_a_commit():
    for workflow in (ROOT / ".github/workflows").glob("*.yml"):
        for action in re.findall(r"uses:\s*(\S+)", workflow.read_text(encoding="utf-8")):
            if not action.startswith("./"):
                assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", action), (workflow.name, action)
