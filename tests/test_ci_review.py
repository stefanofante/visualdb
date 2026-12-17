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


def test_publication_requires_native_install_and_upgrade_of_the_same_bytes():
    workflows = ROOT / ".github/workflows"
    desktop = yaml.safe_load((workflows / "desktop.yml").read_text("utf-8"))["jobs"]
    assert "github.event_name == 'push'" in desktop["publish"]["if"]
    assert "github.ref == 'refs/heads/release'" in desktop["publish"]["if"]
    assert "install" in desktop["publish"]["needs"]
    assert set(desktop["install"]["needs"]) == {"desktop"}
    assert set(desktop["publish"]["needs"]) == {"desktop", "install"}
    assert "acustica" not in desktop
    assert not (workflows / "acustica.yml").exists()
    smoke = (ROOT / "scripts/smoke_installed.py").read_text("utf-8")
    assert "verify_worksheets(page, url, demo)" in smoke
    assert "from editions.acustica.smoke import verify_worksheets" in smoke
    assert desktop["install"]["with"]["candidate"] is True
    install = yaml.safe_load((workflows / "installed.yml").read_text("utf-8"))["jobs"]["install"]
    assert set(install["strategy"]["matrix"]["mode"]) == {"clean", "upgrade"}
    commands = "\n".join(step.get("run", "") for step in install["steps"])
    for command in ["smoke_installed.py", "desktop_metadata.py --verify",
                    "check_installers.py previous", "check_installers.py retained",
                    "check_installers.py verify", "check_installers.py record"]:
        assert command in commands
    release = (workflows / "release.yml").read_text("utf-8")
    assert "--clobber" not in release and "gh release edit" not in release
    assert release.index("check_installers.py") < release.index("git push")
    assert "acustica-" not in commands.lower()
    assert "acustica-" not in release.lower()
    assert 'wc -l)" -eq 2' in release
    assert 'len(release["assets"]) == 2' in release
    assert "gh release create" in release and "--verify-tag" in release


def test_native_install_receipt_rejects_replaced_bytes(tmp_path, monkeypatch):
    import pytest
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    import check_installers as checks

    monkeypatch.setattr(checks, "project_version", lambda: "1.2.6.0")
    for platform in ("windows", "macos"):
        receipt = tmp_path / (platform + ".json")
        import json
        binary = tmp_path / checks.installer_name(platform, "1.2.6.0")
        binary.write_bytes(b"integrated")
        checks.receipt(platform, tmp_path, receipt, False)
        assert list(json.loads(receipt.read_text("utf-8"))) == [binary.name]
        checks.receipt(platform, tmp_path, receipt, True)
        binary.write_bytes(b"modified")
        with pytest.raises(ValueError, match="Unverified"):
            checks.receipt(platform, tmp_path, receipt, True)


def test_windows_setup_uses_fixed_versions_and_the_installer_registration_ids():
    install = yaml.safe_load(
        (ROOT / ".github/workflows/installed.yml").read_text("utf-8")
    )["jobs"]["install"]
    commands = "\n".join(step.get("run", "") for step in install["steps"])
    ids = re.findall(
        r'#define ProductId "([{][{][A-F0-9-]+[}])"',
        (ROOT / "packaging/windows.iss").read_text("utf-8"),
    )
    assert ids == ["{{2B365F56-C829-4FE7-A607-A2A81DA18930}"]
    assert "BA89DAB7" not in commands
    for app_id in ids:
        assert app_id[1:] in commands
    assert "${appId}_is1" in commands
    assert "Assert-SetupIdentity (Get-Item" in commands
    for field in ("File", "Product"):
        assert f"{field}Version.TrimEnd(' ')" in commands
        for part in ("Major", "Minor", "Build", "Private"):
            assert f"{field}{part}Part" in commands


def test_installed_shutdown_only_targets_the_launched_tree(monkeypatch, tmp_path):
    import subprocess
    from unittest.mock import Mock

    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from types import SimpleNamespace
    import smoke_installed

    command = Mock()
    monkeypatch.setattr(subprocess, "run", command)
    monkeypatch.setattr(smoke_installed, "sys", SimpleNamespace(platform="win32"))
    process = Mock(pid=73, args=[str(tmp_path / "DBVisual.exe")])
    process.poll.return_value = None
    smoke_installed.close_desktop(process, 81)
    assert command.call_count == 1
    assert command.call_args.kwargs["env"]["DBVISUAL_WINDOW_PID"] == "81"
    process.wait.side_effect = [subprocess.TimeoutExpired("desktop", 15), 0]
    smoke_installed.close_desktop(process, 81)
    command.assert_called_with(["taskkill", "/PID", "73", "/T", "/F"], check=False)
    command.reset_mock()
    process.poll.return_value = 0
    smoke_installed.close_desktop(process, 81)
    command.assert_not_called()
