"""Contracts for stable coupled updates and lockfile-only dependency audits."""

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

from scripts import dependency_audit as audit
from scripts import update_vite_plus as upgrade

NOW = datetime(2026, 12, 31, tzinfo=UTC)


@pytest.fixture
def registry_connection(monkeypatch):
    upgrade.fetch_package.cache_clear()
    connection = Mock()
    factory = Mock(return_value=connection)
    monkeypatch.setattr(upgrade, "HTTPSConnection", factory, raising=False)
    # Keep the pre-fix code offline during the regression test.
    monkeypatch.setattr(
        upgrade, "urlopen", Mock(side_effect=RuntimeError("Unexpected URL opener")), raising=False
    )
    yield factory, connection
    upgrade.fetch_package.cache_clear()


def registry_response(connection, status=200, body=b'{"dist-tags": {"latest": "1.2.0"}}'):
    response = BytesIO(body)
    response.status = status
    connection.getresponse.return_value = response
    return response


@pytest.mark.parametrize(
    ("name", "path"),
    [
        ("vite-plus", "/vite-plus"),
        ("@voidzero-dev/vite-plus-core", "/%40voidzero-dev%2Fvite-plus-core"),
        ("vitest", "/vitest"),
        ("@vitest/coverage-v8", "/%40vitest%2Fcoverage-v8"),
    ],
)
def test_registry_fetch_uses_only_expected_https_host_and_path(registry_connection, name, path):
    factory, connection = registry_connection
    response = registry_response(connection)
    metadata = upgrade.fetch_package(name)
    assert metadata == {"dist-tags": {"latest": "1.2.0"}}
    assert upgrade.fetch_package(name) is metadata
    factory.assert_called_once_with("registry.npmjs.org", timeout=30)
    connection.request.assert_called_once_with("GET", path, headers={"Accept": "application/json"})
    connection.getresponse.assert_called_once_with()
    connection.close.assert_called_once_with()
    assert response.closed


@pytest.mark.parametrize("name", ["vite", "not-in-maintenance-scope"])
def test_registry_rejects_unknown_package_before_connecting(registry_connection, name):
    factory, _ = registry_connection
    with pytest.raises(ValueError, match="Unsupported package"):
        upgrade.fetch_package(name)
    factory.assert_not_called()


@pytest.mark.parametrize("status", [301, 302, 307, 308, 404, 503])
def test_registry_rejects_non_success_without_following_redirect(registry_connection, status):
    factory, connection = registry_connection
    response = registry_response(connection, status)
    with pytest.raises(RuntimeError, match=f"HTTP {status}"):
        upgrade.fetch_package("vite-plus")
    factory.assert_called_once()
    connection.request.assert_called_once()
    connection.close.assert_called_once_with()
    assert response.closed


def test_registry_failure_is_not_cached_and_connection_is_closed(registry_connection):
    factory, connection = registry_connection
    response = registry_response(connection, body=b"not JSON")
    with pytest.raises(json.JSONDecodeError):
        upgrade.fetch_package("vite-plus")
    assert response.closed
    connection.close.assert_called_once_with()
    connection.request.side_effect = TimeoutError("network timed out")
    with pytest.raises(TimeoutError):
        upgrade.fetch_package("vite-plus")
    assert connection.close.call_count == 2
    connection.request.side_effect = None
    registry_response(connection)
    assert upgrade.fetch_package("vite-plus") == {"dist-tags": {"latest": "1.2.0"}}
    assert factory.call_count == 3
    assert connection.close.call_count == 3


def packument(latest, releases):
    return {
        "dist-tags": {"latest": latest},
        "versions": {
            version: {"version": version, **metadata} for version, _, metadata in releases
        },
        "time": {version: (NOW - timedelta(days=age)).isoformat() for version, age, _ in releases},
    }


def manifest():
    return {
        "devDependencies": {
            "vite-plus": "1.1.0",
            "vite": "npm:@voidzero-dev/vite-plus-core@8.0.1000",
            "vitest": "5.0.0",
            "@vitest/coverage-v8": "5.0.0",
            "typescript": "^7.0.0",
        },
        "overrides": {
            "vite": "npm:@voidzero-dev/vite-plus-core@8.0.1000",
            "vitest": "5.0.0",
            "dompurify": "3.5.2",
        },
    }


def registry(latest_age=1, previous_age=8, core_age=8):
    deps = {
        "dependencies": {"vite": "npm:@voidzero-dev/vite-plus-core@8.2.3000", "vitest": "5.1.2"}
    }
    data = {
        "vite-plus": packument(
            "1.3.0",
            [
                ("1.3.0", latest_age, deps),
                ("1.2.0", previous_age, deps),
                ("1.4.0-rc.1", 20, deps),
                ("1.1.0", 30, deps),
            ],
        ),
        "@voidzero-dev/vite-plus-core": packument("8.2.3000", [("8.2.3000", core_age, {})]),
        "vitest": packument("5.1.2", [("5.1.2", 15, {})]),
        "@vitest/coverage-v8": packument("5.1.2", [("5.1.2", 15, {})]),
    }
    return data


@pytest.mark.parametrize(
    ("latest_age", "previous_age", "core_age", "expected"),
    [(8, 9, 8, "1.3.0"), (1, 8, 8, "1.2.0"), (1, 2, 8, None), (8, 9, 1, None), (7, 9, 7, "1.3.0")],
)
def test_selects_highest_eligible_of_two_stable_releases(
    latest_age, previous_age, core_age, expected
):
    plan = upgrade.select_update(
        manifest(), registry(latest_age, previous_age, core_age).__getitem__, NOW
    )
    assert (plan.version if plan else None) == expected
    if plan:
        assert plan.core == "8.2.3000"
        assert plan.vitest == "5.1.2"


def test_never_downgrades_and_rejects_floating_pins():
    m = manifest()
    m["devDependencies"]["vite-plus"] = "1.4.0"
    assert upgrade.select_update(m, registry().__getitem__, NOW) is None
    m["devDependencies"]["vite-plus"] = "latest"
    with pytest.raises(ValueError):
        upgrade.select_update(m, registry().__getitem__, NOW)


@pytest.mark.parametrize(
    "field", ["missing_time", "floating_alias", "deprecated_core", "missing_coverage"]
)
def test_bad_or_unpublished_metadata_fails_closed(field):
    data = registry(10, 10, 10)
    if field == "missing_time":
        del data["vite-plus"]["time"]["1.3.0"]
    elif field == "floating_alias":
        data["vite-plus"]["versions"]["1.3.0"]["dependencies"]["vite"] = (
            "npm:@voidzero-dev/vite-plus-core@latest"
        )
    elif field == "deprecated_core":
        data["@voidzero-dev/vite-plus-core"]["versions"]["8.2.3000"]["deprecated"] = "Do not use"
    else:
        del data["@vitest/coverage-v8"]["versions"]["5.1.2"]
    with pytest.raises((KeyError, ValueError)):
        upgrade.select_update(manifest(), data.__getitem__, NOW)


def test_apply_updates_only_coupled_pins_and_preserves_other_overrides():
    m = manifest()
    plan = upgrade.select_update(m, registry().__getitem__, NOW)
    updated = upgrade.apply_update(m, plan)
    assert updated["devDependencies"] == {
        "vite-plus": "1.2.0",
        "vite": "npm:@voidzero-dev/vite-plus-core@8.2.3000",
        "vitest": "5.1.2",
        "@vitest/coverage-v8": "5.1.2",
        "typescript": "^7.0.0",
    }
    assert updated["overrides"] == {
        "vite": "npm:@voidzero-dev/vite-plus-core@8.2.3000",
        "vitest": "5.1.2",
        "dompurify": "3.5.2",
    }
    assert m["devDependencies"]["vite-plus"] == "1.1.0"
    with pytest.raises(ValueError):
        upgrade.apply_update(updated, plan)


def finding(package="demo", ident=42, severity="high"):
    return {package: [{"id": ident, "severity": severity}]}


def test_audit_distinguishes_vulnerabilities_from_scan_failures():
    assert audit.parse_audit(CompletedProcess([], 0, "{}", "")) == set()
    assert audit.parse_audit(CompletedProcess([], 1, json.dumps(finding()), "")) == {
        audit.Finding("demo", 42, "high")
    }


@pytest.mark.parametrize(
    ("code", "stdout", "stderr"),
    [
        (1, "{}", ""),
        (0, json.dumps(finding()), ""),
        (2, "{}", ""),
        (1, "not json", ""),
        (0, "[]", ""),
        (0, "{}", "registry skipped"),
        (1, json.dumps({"demo": [{"id": 42}]}), ""),
    ],
)
def test_audit_rejects_incomplete_or_inconsistent_results(code, stdout, stderr):
    with pytest.raises((ValueError, RuntimeError)):
        audit.parse_audit(CompletedProcess([], code, stdout, stderr))


def test_audit_runs_both_lockfiles_even_after_failure(tmp_path, monkeypatch):
    calls = []

    def run(directory, bun):
        calls.append(directory)
        if directory == tmp_path:
            raise RuntimeError("network failure")
        return {audit.Finding("demo", 42, "high")}

    monkeypatch.setattr(audit, "audit_lock", run)
    assert audit.audit_project(tmp_path, "bun") == 2
    assert calls == [tmp_path, tmp_path / "frontend"]


def test_candidate_must_not_introduce_new_advisories_or_keep_vite_advisories():
    old = {audit.Finding("unrelated", 42, "high"), audit.Finding("vite-plus", 43, "high")}
    upgrade.check_audit(old, {audit.Finding("unrelated", 42, "high")})
    with pytest.raises(ValueError):
        upgrade.check_audit(old, old)
    with pytest.raises(ValueError):
        upgrade.check_audit(old, {audit.Finding("new-package", 99, "moderate")})


def test_existing_open_pr_blocks_duplicate():
    assert upgrade.has_vite_update(
        [{"title": "fix(deps): Vite+ 1.12.0", "head": {"ref": "fix/vite-plus-1.12.0"}}]
    )
    assert not upgrade.has_vite_update([{"title": "Update React", "head": {"ref": "chore/react"}}])


@pytest.fixture
def planned_update(tmp_path, monkeypatch):
    root = tmp_path
    frontend = root / "frontend"
    frontend.mkdir()
    config = frontend / "package.json"
    config.write_text(json.dumps(manifest()), encoding="utf-8")
    lock = frontend / "bun.lock"
    lock.write_text("{}", encoding="utf-8")
    plan = upgrade.Plan("1.1.0", "1.2.0", "8.2.3000", "5.1.2")
    monkeypatch.setattr(upgrade, "ROOT", root)
    monkeypatch.setattr(upgrade, "MANIFEST", config)
    monkeypatch.setattr(upgrade, "LOCK", lock)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repo")
    monkeypatch.setattr(upgrade, "select_update", lambda *_: plan)
    return plan, tmp_path / "plan.json", tmp_path / "output"


@pytest.mark.parametrize("existing", ["none", "open_issue", "closed_issue", "open_pr"])
def test_plan_creates_issue_before_writing_plan_and_avoids_duplicates(
    planned_update, monkeypatch, existing
):
    plan, path, output = planned_update
    calls = []

    def run(*args):
        calls.append(args)
        assert not path.exists()
        if args[:2] == ("gh", "api") and "pulls?" in args[-1]:
            return json.dumps(
                [[{"title": "Vite+ update", "head": {"ref": plan.branch}}]]
                if existing == "open_pr"
                else [[]]
            )
        if args[:2] == ("gh", "api"):
            return json.dumps({"draft": False, "prerelease": False, "tag_name": f"v{plan.version}"})
        if args[:3] == ("gh", "issue", "list"):
            return json.dumps(
                [
                    {
                        "title": plan.title,
                        "number": 17,
                        "state": "OPEN" if existing == "open_issue" else "CLOSED",
                    }
                ]
                if existing.endswith("_issue")
                else []
            )
        assert args[:3] == ("gh", "issue", "create")
        assert plan.title in args and plan.release in args[-1]
        return "https://github.com/example/repo/issues/17"

    monkeypatch.setattr(upgrade, "run", run)
    upgrade.plan_workflow(path, output)
    if existing in {"closed_issue", "open_pr"}:
        assert not path.exists()
        assert output.read_text() == "update=false\n"
    else:
        assert upgrade.read_plan(path) == (plan, 17)
        assert output.read_text() == "update=true\n"
    assert any(call[:3] == ("gh", "issue", "create") for call in calls) == (existing == "none")


@pytest.mark.parametrize("new_finding", [False, True])
def test_prepare_runs_lockfile_only_and_rejects_new_advisories(
    planned_update, monkeypatch, new_finding
):
    plan, path, _ = planned_update
    from dataclasses import asdict

    path.write_text(json.dumps({"plan": asdict(plan), "issue": 17}), encoding="utf-8")
    monkeypatch.setattr(upgrade, "require_pinned_bun", lambda root: None)
    results = iter([set(), {audit.Finding("demo", 42, "high")} if new_finding else set()])
    monkeypatch.setattr(upgrade, "audit_lock", lambda directory: next(results))
    calls = []
    monkeypatch.setattr(upgrade.subprocess, "run", lambda args, **kwargs: calls.append(args))
    if new_finding:
        with pytest.raises(ValueError):
            upgrade.prepare(path)
    else:
        upgrade.prepare(path)
    assert (
        json.loads(upgrade.MANIFEST.read_text(encoding="utf-8"))["devDependencies"]["vite-plus"]
        == plan.version
    )
    assert calls[0] == [
        "bun",
        "install",
        "--lockfile-only",
        "--ignore-scripts",
        "--minimum-release-age=604800",
    ]
    assert len(calls) == (1 if new_finding else 2)
    if not new_finding:
        assert calls[1] == [
            "bun",
            "install",
            "--frozen-lockfile",
            "--lockfile-only",
            "--ignore-scripts",
        ]


@pytest.mark.parametrize("unexpected", [False, True])
def test_publish_is_only_a_draft_and_rejects_unrelated_files(
    planned_update, monkeypatch, unexpected
):
    plan, path, _ = planned_update
    from dataclasses import asdict

    path.write_text(json.dumps({"plan": asdict(plan), "issue": 17}), encoding="utf-8")
    upgrade.MANIFEST.write_text(
        json.dumps(upgrade.apply_update(manifest(), plan)), encoding="utf-8"
    )
    calls = []

    def run(*args):
        calls.append(args)
        if args == ("git", "diff", "--name-only"):
            return "frontend/package.json\nfrontend/bun.lock" + (
                "\nREADME.md" if unexpected else ""
            )
        return ""

    monkeypatch.setattr(upgrade, "run", run)
    if unexpected:
        with pytest.raises(RuntimeError):
            upgrade.publish(path)
        assert len(calls) == 1
    else:
        upgrade.publish(path)
        assert ("git", "push", "origin", plan.branch) in calls
        assert calls[-1][:4] == ("gh", "pr", "create", "--draft")
        assert "Refs #17" in calls[-1][-1]
        assert not any("merge" in call or "--force" in call for call in calls)


def test_audit_rejects_non_string_severity():
    with pytest.raises(ValueError):
        audit.parse_audit(CompletedProcess([], 1, json.dumps(finding(severity=[])), ""))
