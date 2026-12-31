"""Contracts for reading, validating and comparing tool update metadata."""

import json
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import tool_version_upgrade as upgrade

OLD_SHA = "a" * 40
NEW_SHA = "b" * 40
NOW = datetime(2026, 12, 31, 0, 0, tzinfo=UTC)
CURRENT = {"bun": "1.5.0", "vcpkg": OLD_SHA, "clang": "23.1.7"}
LATEST = {"bun": "1.5.1", "vcpkg": NEW_SHA, "clang": "23.1.8"}
ROOT = Path(__file__).resolve().parents[2]


def test_read_current_uses_exact_pins(tmp_path):
    (tmp_path / "mise.toml").write_text(
        '[tools]\nbun = "1.5.0"\n[tools."github:llvm/llvm-project"]\nversion = "23.1.7"\n',
        encoding="utf-8",
    )
    (tmp_path / "vcpkg.json").write_text(json.dumps({"builtin-baseline": OLD_SHA}))
    assert upgrade.read_current(tmp_path) == CURRENT


@pytest.mark.parametrize("value", ["latest", "1.5", "1.5.1-rc.1", "", " 1.5.1"])
def test_rejects_non_exact_versions(value):
    with pytest.raises(ValueError, match="exact"):
        upgrade.exact_version(value)


@pytest.mark.parametrize("value", ["", "a" * 39, "b" * 41, "g" * 40, "A" * 40])
def test_rejects_non_exact_sha(value):
    with pytest.raises(ValueError, match="SHA"):
        upgrade.exact_sha(value)


def test_fetch_latest_matches_existing_release_sources():
    api = Mock(
        side_effect=["bun-v1.5.1", "main", NEW_SHA, "2026-12-17T00:00:00Z", "llvmorg-23.1.8"]
    )
    result = upgrade.fetch_latest(OLD_SHA, api)
    assert result == {**LATEST, "vcpkg_current_date": "2026-12-17T00:00:00Z"}
    paths = [call.args[0] for call in api.call_args_list]
    assert paths == [
        "repos/oven-sh/bun/releases/latest",
        "repos/microsoft/vcpkg",
        "repos/microsoft/vcpkg/git/refs/heads/main",
        f"repos/microsoft/vcpkg/commits/{OLD_SHA}",
        "repos/llvm/llvm-project/releases",
    ]


@pytest.mark.parametrize(
    "responses",
    [
        ["bun-vlatest"],
        ["bun-v1.5.1", ""],
        ["bun-v1.5.1", "main", "bad"],
        ["bun-v1.5.1", "main", NEW_SHA, "not a date"],
        ["bun-v1.5.1", "main", NEW_SHA, "", "llvmorg-23.1"],
    ],
)
def test_invalid_metadata_stops_detection(responses):
    with pytest.raises(ValueError):
        upgrade.fetch_latest(OLD_SHA, Mock(side_effect=responses))


def test_unavailable_commit_date_retains_existing_fallback():
    api = Mock(
        side_effect=[
            "bun-v1.5.1",
            "main",
            NEW_SHA,
            subprocess.CalledProcessError(1, ["gh"]),
            "llvmorg-23.1.8",
        ]
    )
    assert upgrade.fetch_latest(OLD_SHA, api)["vcpkg_current_date"] == ""


@pytest.mark.parametrize("age,needs_update", [(13, False), (14, True), (15, True)])
def test_staleness_boundary_uses_fourteen_complete_days(age, needs_update):
    date = (NOW - timedelta(days=age)).isoformat()
    assert upgrade.compare_versions(CURRENT, LATEST, date, "all", NOW) == {
        "bun": True,
        "vcpkg": needs_update,
        "clang": True,
    }


@pytest.mark.parametrize(
    "selection,expected",
    [
        ("all", {"bun": True, "vcpkg": True, "clang": True}),
        ("bun", {"bun": True, "vcpkg": False, "clang": False}),
        ("vcpkg", {"bun": False, "vcpkg": True, "clang": False}),
        ("clang-format", {"bun": False, "vcpkg": False, "clang": True}),
        ("vite-plus", {"bun": False, "vcpkg": False, "clang": False}),
    ],
)
def test_selection_and_missing_date(selection, expected):
    assert upgrade.compare_versions(CURRENT, LATEST, "", selection, NOW) == expected


def test_equal_versions_never_update_even_without_date():
    assert upgrade.compare_versions(CURRENT, CURRENT, "", "all", NOW) == dict.fromkeys(
        CURRENT, False
    )


def test_invalid_metadata_and_selection_do_not_get_compared():
    with pytest.raises(ValueError):
        upgrade.compare_versions(CURRENT, {**LATEST, "bun": "latest"}, "", "all", NOW)
    with pytest.raises(ValueError):
        upgrade.compare_versions(CURRENT, LATEST, "", "unknown", NOW)


@pytest.mark.parametrize("number,expected", [("", False), ("123", True)])
def test_existing_pr_is_a_validated_number(number, expected):
    query = Mock(return_value=number)
    assert upgrade.existing_pr("vcpkg", query) == expected
    query.assert_called_once_with("vcpkg")


def test_invalid_pr_response_fails_closed():
    with pytest.raises(ValueError):
        upgrade.existing_pr("vcpkg", Mock(return_value="unknown"))


def test_workflow_uses_data_only_for_detection():
    workflow = (ROOT / ".github/workflows/tool-version-upgrade.yml").read_text(encoding="utf-8")
    for command in ("current", "latest", "compare"):
        assert f"run: python3 -m scripts.tool_version_upgrade {command}" in workflow
    assert "CURRENT_VCPKG: ${{ steps.current.outputs.vcpkg }}" in workflow
    assert "LATEST_BUN: ${{ steps.latest.outputs.bun }}" in workflow


def test_github_output_does_not_accept_multiline_values(tmp_path, monkeypatch):
    output = tmp_path / "output"
    output.write_text("existing=true\n", encoding="utf-8")
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    with pytest.raises(ValueError, match="single.line"):
        upgrade.write_outputs({"bun": "1.5.1\nadditional line"})
    assert output.read_text(encoding="utf-8") == "existing=true\n"


def test_compare_cli_preserves_output_contract(tmp_path, monkeypatch):
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("INPUT_TOOL", "all")
    monkeypatch.setenv("VCPKG_CURRENT_DATE", "")
    for prefix, versions in (("CURRENT", CURRENT), ("LATEST", LATEST)):
        for tool, version in versions.items():
            monkeypatch.setenv(f"{prefix}_{tool.upper()}", version)
    monkeypatch.setattr("sys.argv", ["tool_version_upgrade", "compare"])
    upgrade.main()
    assert output.read_bytes() == b"bun=true\nvcpkg=true\nclang=true\n"
    monkeypatch.setenv("LATEST_BUN", "latest")
    with pytest.raises(ValueError):
        upgrade.main()
    assert output.read_bytes() == b"bun=true\nvcpkg=true\nclang=true\n"


def test_api_passes_query_and_path_as_separate_arguments(monkeypatch):
    run = Mock(return_value=Mock(stdout="bun-v1.5.1\n"))
    monkeypatch.setattr(upgrade.subprocess, "run", run)
    assert upgrade.gh_api("repos/oven-sh/bun/releases/latest", ".tag_name") == "bun-v1.5.1"
    run.assert_called_once_with(
        ["gh", "api", "repos/oven-sh/bun/releases/latest", "--jq", ".tag_name"],
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
