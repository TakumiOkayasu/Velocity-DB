"""Regression contracts for GitHub Actions values passed as command arguments."""

import re
import shlex
from pathlib import Path

import pytest

from scripts.check_ci_results import main

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github/workflows"


def step(workflow: str, name: str) -> str:
    marker = f"      - name: {name}\n"
    assert workflow.count(marker) == 1
    body = workflow.split(marker, 1)[1]
    return re.split(r"(?m)^ {0,6}\S", body, maxsplit=1)[0]


def commands(body: str) -> list[str]:
    match = re.search(r"(?m)^        run: (\||>-)\n((?:^ {10}[^\n]*\n)+)", body)
    assert match is not None
    lines = [line.strip() for line in match[2].splitlines()]
    return [" ".join(lines)] if match[1] == ">-" else lines


def ci_arguments(body: str, env: dict[str, str]) -> list[str]:
    (run,) = commands(body)
    argv = shlex.split(run)
    assert argv[:2] == ["python3", "scripts/check_ci_results.py"]
    return [env[arg[1:]] if arg.startswith("$") else arg for arg in argv[2:]]


@pytest.mark.parametrize(
    "result,expected",
    [
        ("success", 0),
        ("failure", 1),
        ("cancelled", 1),
        ("skipped", 1),
        ("", 1),
    ],
)
def test_frontend_gate_receives_matrix_result_as_data(result, expected):
    workflow = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    body = step(workflow, "Require all frontend platforms to pass")
    assert "          FRONTEND_RESULT: ${{ needs.build-frontend-platform.result }}" in body
    assert commands(body) == [
        'python3 scripts/check_ci_results.py --frontend-result "$FRONTEND_RESULT"'
    ]
    assert main(ci_arguments(body, {"FRONTEND_RESULT": result})) == expected


@pytest.mark.parametrize(
    "required,backend,expected",
    [
        ("true", "success", 0),
        ("true", "skipped", 1),
        ("false", "skipped", 0),
        ("false", "failure", 1),
        ("false", "cancelled", 1),
    ],
)
def test_aggregate_gate_keeps_required_backend_contract(required, backend, expected):
    workflow = (WORKFLOWS / "ci.yml").read_text(encoding="utf-8")
    body = step(workflow, "Check all jobs passed")
    bindings = {
        "LINT_CPP_RESULT": "needs.lint-cpp.result",
        "LINT_FRONTEND_RESULT": "needs.lint-frontend.result",
        "BUILD_FRONTEND_RESULT": "needs.build-frontend.result",
        "BUILD_BACKEND_RESULT": "needs.build-backend.result",
        "BACKEND_REQUIRED": "needs.lint-cpp.outputs.backend-required",
    }
    for name, expression in bindings.items():
        assert f"          {name}: ${{{{ {expression} }}}}" in body
    assert commands(body) == [
        'python3 scripts/check_ci_results.py --lint-cpp "$LINT_CPP_RESULT" '
        '--lint-frontend "$LINT_FRONTEND_RESULT" --build-frontend "$BUILD_FRONTEND_RESULT" '
        '--build-backend "$BUILD_BACKEND_RESULT" --backend-required "$BACKEND_REQUIRED"'
    ]
    env = dict.fromkeys(bindings, "success")
    env.update(BUILD_BACKEND_RESULT=backend, BACKEND_REQUIRED=required)
    assert main(ci_arguments(body, env)) == expected
    for name in ("LINT_CPP_RESULT", "LINT_FRONTEND_RESULT", "BUILD_FRONTEND_RESULT"):
        assert main(ci_arguments(body, {**env, name: "failure"})) == 1


def test_dependabot_keeps_check_merge_and_review_policy():
    workflow = (WORKFLOWS / "dependabot-auto-merge.yml").read_text(encoding="utf-8")
    assert "    if: github.actor == 'dependabot[bot]'" in workflow
    assert "      PR_NUMBER: ${{ github.event.pull_request.number }}" in workflow
    wait = step(workflow, "Wait for required checks")
    merge = step(workflow, "Merge minor and patch updates")
    review = step(workflow, "Request review for major updates")
    for body in (wait, merge):
        assert "steps.metadata.outputs.update-type == 'version-update:semver-minor' ||" in body
        assert "steps.metadata.outputs.update-type == 'version-update:semver-patch'" in body
        assert "continue-on-error" not in body
    assert "if: steps.metadata.outputs.update-type == 'version-update:semver-major'" in review
    assert workflow.index("name: Wait for required checks") < workflow.index(
        "name: Merge minor and patch updates"
    )
    assert commands(wait) == ['gh pr checks "$PR_NUMBER" --required --watch --fail-fast']
    assert commands(merge) == ['gh pr merge --squash "$PR_NUMBER"']
    assert commands(review) == [
        'gh pr edit "$PR_NUMBER" --add-reviewer TakumiOkayasu',
        'gh pr comment "$PR_NUMBER" --body "⚠️ This is a **major version update**. @TakumiOkayasu please review manually before merging."',
    ]
    for body in (wait, merge, review):
        assert "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in body
