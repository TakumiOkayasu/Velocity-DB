"""Audit the repository's two Bun lockfiles without installing dependencies."""

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from scripts.update_mise_tool import current_version

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = re.compile(r"(?:@[a-zA-Z0-9_.-]+/)?[a-zA-Z0-9_.-]+\Z")
SEVERITIES = {"info", "low", "moderate", "high", "critical"}


@dataclass(frozen=True, order=True)
class Finding:
    package: str
    identifier: int
    severity: str


def parse_audit(result: subprocess.CompletedProcess[str]) -> set[Finding]:
    """Distinguish an advisory response from a failed or incomplete scan."""
    if result.returncode not in (0, 1) or result.stderr.strip():
        raise RuntimeError("Bun audit did not complete cleanly")
    data = json.loads(result.stdout)
    if not isinstance(data, dict):
        raise ValueError("Expected a package-to-advisories object")
    findings = set()
    for package, advisories in data.items():
        if not PACKAGE.fullmatch(package) or not isinstance(advisories, list) or not advisories:
            raise ValueError("Invalid advisory response")
        for item in advisories:
            if not isinstance(item, dict):
                raise ValueError("Invalid advisory record")
            identifier, severity = item.get("id"), item.get("severity")
            if (
                type(identifier) is not int
                or identifier <= 0
                or not isinstance(severity, str)
                or severity not in SEVERITIES
            ):
                raise ValueError("Invalid advisory identity or severity")
            findings.add(Finding(package, identifier, severity))
    if bool(findings) != (result.returncode == 1):
        raise ValueError("Audit exit code disagrees with the advisory response")
    return findings


def require_pinned_bun(root: Path, bun: str = "bun") -> None:
    expected = current_version(root / "mise.toml", "bun")
    actual = subprocess.run(
        [bun, "--version"], check=True, capture_output=True, text=True, timeout=10
    )
    if actual.stdout.strip() != expected:
        raise RuntimeError(f"Expected pinned Bun {expected}")


def audit_lock(directory: Path, bun: str = "bun") -> set[Finding]:
    if not (directory / "bun.lock").is_file():
        raise RuntimeError("Missing bun.lock")
    return parse_audit(
        subprocess.run(
            [bun, "audit", "--json"],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    )


def audit_project(root: Path, bun: str = "bun") -> int:
    status = 0
    for directory in (root, root / "frontend"):
        label = directory.relative_to(root) / "bun.lock"
        try:
            findings = audit_lock(directory, bun)
        except OSError, ValueError, RuntimeError, subprocess.SubprocessError:
            print(f"{label}: audit failed or incomplete")
            status = 2
            continue
        print(f"{label}: {len(findings)} known advisories")
        for item in sorted(findings):
            print(f"  {item.package}: {item.severity} (npm advisory {item.identifier})")
        if findings:
            status = max(status, 1)
    return status


def main() -> int:
    require_pinned_bun(ROOT)
    return audit_project(ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
