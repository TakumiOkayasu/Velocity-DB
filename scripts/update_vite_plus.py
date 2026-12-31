"""Propose a coupled Vite+ upgrade in the existing scheduled tool workflow."""

import argparse
import json
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from http import HTTPStatus
from pathlib import Path
from urllib.request import HTTPSHandler, OpenerDirector, ProxyHandler

from scripts.dependency_audit import Finding, audit_lock, require_pinned_bun

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "frontend/package.json"
LOCK = ROOT / "frontend/bun.lock"
AGE = timedelta(days=7)
VERSION = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\Z")
CORE_PACKAGE = "@voidzero-dev/vite-plus-core"
ALIAS = f"npm:{CORE_PACKAGE}@"
REGISTRY_URLS = {
    "vite-plus": "https://registry.npmjs.org/vite-plus",
    CORE_PACKAGE: "https://registry.npmjs.org/%40voidzero-dev%2Fvite-plus-core",
    "vitest": "https://registry.npmjs.org/vitest",
    "@vitest/coverage-v8": "https://registry.npmjs.org/%40vitest%2Fcoverage-v8",
}
COUPLED = REGISTRY_URLS.keys() | {"vite"}


def version_key(version: str) -> tuple[int, ...]:
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError("Expected an exact stable version")
    return tuple(map(int, version.split(".")))


@dataclass(frozen=True)
class Plan:
    current: str
    version: str
    core: str
    vitest: str

    def __post_init__(self) -> None:
        for version in (self.current, self.version, self.core, self.vitest):
            version_key(version)
        if version_key(self.version) <= version_key(self.current):
            raise ValueError("Update must advance the current version")

    @property
    def pins(self) -> dict[str, str]:
        return {
            "vite-plus": self.version,
            "vite": ALIAS + self.core,
            "vitest": self.vitest,
            "@vitest/coverage-v8": self.vitest,
        }

    @property
    def title(self) -> str:
        return f"Vite+ {self.version} 互換性検証"

    @property
    def branch(self) -> str:
        return f"chore/upgrade-vite-plus-{self.version}"

    @property
    def release(self) -> str:
        return f"https://github.com/voidzero-dev/vite-plus/releases/tag/v{self.version}"


def eligible(metadata: dict, version: str, now: datetime) -> bool:
    release = metadata["versions"][version]
    if release["version"] != version or release.get("deprecated"):
        raise ValueError("Missing, inconsistent or deprecated release")
    timestamp = datetime.fromisoformat(metadata["time"][version])
    if timestamp.tzinfo is None or timestamp > now:
        raise ValueError("Invalid release publication time")
    return now - timestamp >= AGE


def select_update(manifest: dict, fetch: Callable[[str], dict], now: datetime) -> Plan | None:
    current = manifest["devDependencies"]["vite-plus"]
    current_key = version_key(current)
    meta = fetch("vite-plus")
    latest = meta["dist-tags"]["latest"]
    latest_key = version_key(latest)
    if latest not in meta["versions"]:
        raise ValueError("Latest release is missing")
    # Respect the publisher's latest tag; ignore previews and releases on other tags.
    versions = sorted(
        (v for v in meta["versions"] if VERSION.fullmatch(v) and version_key(v) <= latest_key),
        key=version_key,
        reverse=True,
    )
    for version in versions[:2]:
        if version_key(version) <= current_key:
            break
        if not eligible(meta, version, now):
            continue
        deps = meta["versions"][version]["dependencies"]
        alias = deps["vite"]
        if not isinstance(alias, str) or not alias.startswith(ALIAS):
            raise ValueError("Unexpected Vite core alias")
        plan = Plan(current, version, alias.removeprefix(ALIAS), deps["vitest"])
        releases = (
            (CORE_PACKAGE, plan.core),
            ("vitest", plan.vitest),
            ("@vitest/coverage-v8", plan.vitest),
        )
        if all(eligible(fetch(name), pin, now) for name, pin in releases):
            return plan
    return None


def apply_update(manifest: dict, plan: Plan) -> dict:
    declared = manifest["devDependencies"]
    overrides = manifest["overrides"]
    if declared["vite-plus"] != plan.current:
        raise ValueError("Manifest no longer matches the update plan")
    for name in ("vite", "vitest", "@vitest/coverage-v8"):
        if name not in declared or (name in overrides and overrides[name] != declared[name]):
            raise ValueError("Manifest and overrides disagree")
    if not all(name in overrides for name in ("vite", "vitest")):
        raise ValueError("Missing coupled overrides")
    return {
        **manifest,
        "devDependencies": {**declared, **plan.pins},
        "overrides": {
            **overrides,
            **{name: pin for name, pin in plan.pins.items() if name in overrides},
        },
    }


def check_audit(before: set[Finding], after: set[Finding]) -> None:
    if after - before or any(item.package in COUPLED for item in after):
        raise ValueError(
            "Candidate introduces known advisories or has a vulnerable coupled dependency"
        )


@cache
def fetch_package(name: str) -> dict:
    if name not in REGISTRY_URLS:
        raise ValueError("Unsupported package")
    # Only install HTTPS and proxy handlers; do not install redirect handlers.
    opener = OpenerDirector()
    opener.add_handler(HTTPSHandler())
    opener.add_handler(ProxyHandler())
    with opener.open(REGISTRY_URLS[name], timeout=30) as response:
        if response.status != HTTPStatus.OK:
            raise RuntimeError(f"npm registry returned HTTP {response.status}")
        return json.load(response)


def run(*args: str) -> str:
    return subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, check=True, timeout=120
    ).stdout.strip()


def has_vite_update(pulls: list[dict]) -> bool:
    return any(
        "vite+" in pr["title"].lower() or "vite-plus" in pr["head"]["ref"].lower() for pr in pulls
    )


def plan_workflow(plan_path: Path, output: Path) -> None:
    repo = os.environ["GITHUB_REPOSITORY"]
    pages = json.loads(
        run("gh", "api", "--paginate", "--slurp", f"repos/{repo}/pulls?state=open&per_page=100")
    )
    plan = (
        None
        if has_vite_update([pr for page in pages for pr in page])
        else select_update(
            json.loads(MANIFEST.read_text(encoding="utf-8")), fetch_package, datetime.now(UTC)
        )
    )
    if plan is not None:
        release = json.loads(
            run("gh", "api", f"repos/voidzero-dev/vite-plus/releases/tags/v{plan.version}")
        )
        if release["draft"] or release["prerelease"] or release["tag_name"] != f"v{plan.version}":
            raise ValueError("Expected a published stable GitHub release")
        issues = json.loads(
            run(
                "gh",
                "issue",
                "list",
                "--state",
                "all",
                "--search",
                f'"{plan.title}" in:title',
                "--json",
                "title,number,state",
                "--limit",
                "100",
            )
        )
        matches = [item for item in issues if item["title"] == plan.title]
        if any(item["state"] == "CLOSED" for item in matches):
            print("Compatibility issue already closed; no automatic retry")
            plan = None
        else:
            if matches:
                issue = matches[0]["number"]
            else:
                pins = "\n".join(f"- `{name}`: `{pin}`" for name, pin in plan.pins.items())
                url = run(
                    "gh",
                    "issue",
                    "create",
                    "--title",
                    plan.title,
                    "--body",
                    f"通常更新の候補。公開後7日以上経過した連動依存を検証します。\n\n{pins}\n\n{plan.release}\nhttps://registry.npmjs.org/vite-plus/{plan.version}\n\nCI成功後に人が判断します。",
                )
                issue = int(url.rsplit("/", 1)[-1])
            if type(issue) is not int or issue <= 0:
                raise ValueError("Invalid validation issue number")
            plan_path.write_text(
                json.dumps({"plan": asdict(plan), "issue": issue}), encoding="utf-8"
            )
    with output.open("a", encoding="utf-8") as file:
        file.write(f"update={'true' if plan else 'false'}\n")
    if plan is None:
        print("No eligible update or a proposal is already tracked")


def read_plan(path: Path) -> tuple[Plan, int]:
    data = json.loads(path.read_text(encoding="utf-8"))
    issue = data["issue"]
    if type(issue) is not int or issue <= 0:
        raise ValueError("Invalid validation issue number")
    return Plan(**data["plan"]), issue


def prepare(path: Path) -> None:
    plan, _ = read_plan(path)
    require_pinned_bun(ROOT)
    before = audit_lock(MANIFEST.parent)
    updated = apply_update(json.loads(MANIFEST.read_text(encoding="utf-8")), plan)
    MANIFEST.write_text(json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    subprocess.run(
        [
            "bun",
            "install",
            "--lockfile-only",
            "--ignore-scripts",
            f"--minimum-release-age={int(AGE.total_seconds())}",
        ],
        cwd=MANIFEST.parent,
        check=True,
        timeout=180,
    )
    check_audit(before, audit_lock(MANIFEST.parent))
    subprocess.run(
        ["bun", "install", "--frozen-lockfile", "--lockfile-only", "--ignore-scripts"],
        cwd=MANIFEST.parent,
        check=True,
        timeout=180,
    )


def publish(path: Path) -> None:
    plan, issue = read_plan(path)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    if not all(name in manifest["overrides"] for name in ("vite", "vitest")) or any(
        manifest["devDependencies"].get(name) != pin
        or (name in manifest["overrides"] and manifest["overrides"][name] != pin)
        for name, pin in plan.pins.items()
    ):
        raise ValueError("Prepared manifest does not match the plan")
    expected = {p.relative_to(ROOT).as_posix() for p in (MANIFEST, LOCK)}
    if set(run("git", "diff", "--name-only").splitlines()) != expected or run(
        "git", "diff", "--cached", "--name-only"
    ):
        raise RuntimeError("Unexpected changed or staged files")
    run("git", "diff", "--check")
    run("git", "config", "user.name", "github-actions[bot]")
    run("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    run("git", "switch", "-c", plan.branch)
    run("git", "add", "--", *sorted(expected))
    run("git", "commit", "-m", f"chore(deps): upgrade Vite+ to {plan.version}")
    run("gh", "auth", "setup-git")
    run("git", "push", "origin", plan.branch)
    url = run(
        "gh",
        "pr",
        "create",
        "--draft",
        "--base",
        "main",
        "--head",
        plan.branch,
        "--title",
        f"chore(deps): Vite+ {plan.version} に更新する",
        "--body",
        f"Refs #{issue}\n\n固定Bunでlockfileを再生成し、監査前後の差分を確認しました。Windows/Linuxのlint、build、test、browser smoke、レビューが必要です。自動マージしません。\n\n{plan.release}",
    )
    print(url)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "prepare", "publish"))
    parser.add_argument("plan", type=Path)
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    if args.action == "plan":
        if args.github_output is None:
            parser.error("plan requires --github-output")
        plan_workflow(args.plan, args.github_output)
    elif args.action == "prepare":
        prepare(args.plan)
    else:
        publish(args.plan)


if __name__ == "__main__":
    main()
