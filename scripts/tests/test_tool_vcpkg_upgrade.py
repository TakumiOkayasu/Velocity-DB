"""Keep vcpkg updates and bootstrap tied to a validated manifest baseline."""

import subprocess
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import tool_version_upgrade as upgrade

OLD = "a" * 40
NEW = "b" * 40
ROOT = Path(__file__).resolve().parents[2]


def manifest(root, baseline=OLD):
    path = root / "vcpkg.json"
    source = (
        '{\r\n  "name": "fixture",\r\n  "dependencies": ["libpq"],\r\n'
        f'  "builtin-baseline": "{baseline}"\r\n}}\r\n'
    ).encode()
    path.write_bytes(source)
    return path, source


def test_update_changes_only_the_baseline_bytes(tmp_path):
    path, before = manifest(tmp_path)
    upgrade.update_vcpkg(path, NEW)
    assert path.read_bytes() == before.replace(OLD.encode(), NEW.encode())
    assert upgrade.read_vcpkg_baseline(path) == NEW


@pytest.mark.parametrize("invalid", ["", "latest", "b" * 39, "g" * 40])
def test_invalid_new_sha_leaves_manifest_unchanged(tmp_path, invalid):
    path, before = manifest(tmp_path)
    with pytest.raises(ValueError, match="SHA"):
        upgrade.update_vcpkg(path, invalid)
    assert path.read_bytes() == before


def test_invalid_existing_baseline_is_not_replaced(tmp_path):
    path, before = manifest(tmp_path, "invalid")
    with pytest.raises(ValueError, match="SHA"):
        upgrade.update_vcpkg(path, NEW)
    assert path.read_bytes() == before


@pytest.mark.parametrize("first", [OLD, "invalid"])
def test_ambiguous_baseline_is_not_replaced(tmp_path, first):
    path = tmp_path / "vcpkg.json"
    before = f'{{"builtin-baseline": "{first}", "builtin-baseline": "{NEW}"}}'.encode()
    path.write_bytes(before)
    with pytest.raises(ValueError, match="one"):
        upgrade.update_vcpkg(path, NEW)
    assert path.read_bytes() == before


def test_bootstrap_uses_updated_exact_baseline_in_order(tmp_path, monkeypatch):
    path, _ = manifest(tmp_path)
    upgrade.update_vcpkg(path, NEW)
    events = Mock()
    monkeypatch.setattr(upgrade.subprocess, "run", events.run)
    monkeypatch.setattr(upgrade.build, "_bootstrap_vcpkg", events.bootstrap)
    upgrade.bootstrap_vcpkg(tmp_path)
    assert events.mock_calls == [
        call.run(
            ["git", "clone", "--filter=tree:0", upgrade.build.VCPKG_REPO_URL, "vcpkg"],
            cwd=tmp_path,
            check=True,
        ),
        call.run(["git", "-C", "vcpkg", "checkout", NEW], cwd=tmp_path, check=True),
        call.bootstrap(tmp_path / "vcpkg", None),
    ]


def test_invalid_baseline_stops_before_clone(tmp_path, monkeypatch):
    manifest(tmp_path, "invalid")
    run = Mock()
    bootstrap = Mock()
    monkeypatch.setattr(upgrade.subprocess, "run", run)
    monkeypatch.setattr(upgrade.build, "_bootstrap_vcpkg", bootstrap)
    with pytest.raises(ValueError, match="SHA"):
        upgrade.bootstrap_vcpkg(tmp_path)
    run.assert_not_called()
    bootstrap.assert_not_called()


@pytest.mark.parametrize("fail_at", [0, 1])
def test_git_failure_prevents_bootstrap(tmp_path, monkeypatch, fail_at):
    manifest(tmp_path)
    error = subprocess.CalledProcessError(1, ["git"])
    run = Mock(side_effect=[None] * fail_at + [error])
    bootstrap = Mock()
    monkeypatch.setattr(upgrade.subprocess, "run", run)
    monkeypatch.setattr(upgrade.build, "_bootstrap_vcpkg", bootstrap)
    with pytest.raises(subprocess.CalledProcessError):
        upgrade.bootstrap_vcpkg(tmp_path)
    assert run.call_count == fail_at + 1
    bootstrap.assert_not_called()


def test_workflow_preserves_vcpkg_step_order_and_failure_reporting_shell():
    workflow = (ROOT / ".github/workflows/tool-version-upgrade.yml").read_text(encoding="utf-8")
    job = workflow.split("  upgrade-vcpkg:", 1)[1].split("  upgrade-clang-format:", 1)[0]
    expected = [
        "check-pr vcpkg",
        "update-vcpkg",
        "Setup MSVC",
        "bootstrap-vcpkg",
        "Validate backend build",
        "Run tests",
    ]
    positions = [job.index(step) for step in expected]
    assert positions == sorted(positions)
    failure = job.split("name: Open issue on validation/test failure", 1)[1].split(
        "name: Create PR", 1
    )[0]
    assert "shell: bash" in failure


def test_duplicate_baseline_stops_before_bootstrap(tmp_path, monkeypatch):
    path = tmp_path / "vcpkg.json"
    path.write_text(
        f'{{"builtin-baseline": "{OLD}", "builtin-baseline": "{NEW}"}}', encoding="utf-8"
    )
    run = Mock()
    monkeypatch.setattr(upgrade.subprocess, "run", run)
    with pytest.raises(ValueError, match="one"):
        upgrade.bootstrap_vcpkg(tmp_path)
    run.assert_not_called()
