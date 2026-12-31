"""Validate tool metadata before handing it to the scheduled upgrade workflow."""

import argparse
import json
import os
import re
import subprocess
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from scripts._lib import build
from scripts.update_mise_tool import EXACT_VERSION, current_version

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ("bun", "vcpkg", "clang")
SELECTIONS = {"all", "bun", "vcpkg", "clang-format", "vite-plus"}


def exact_version(value: str) -> str:
    if not isinstance(value, str) or not value.isascii() or not EXACT_VERSION.fullmatch(value):
        raise ValueError("Expected an exact stable tool release")
    return value


def exact_sha(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise ValueError("Expected a full vcpkg commit SHA")
    return value


def unique_manifest_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Expected one entry per vcpkg manifest key")
    return result


def manifest_baseline(source: bytes) -> str:
    manifest = json.loads(source, object_pairs_hook=unique_manifest_object)
    return exact_sha(manifest["builtin-baseline"])


def read_vcpkg_baseline(path: Path) -> str:
    return manifest_baseline(path.read_bytes())


def update_vcpkg(path: Path, new_sha: str) -> None:
    new_sha = exact_sha(new_sha)
    source = path.read_bytes()
    old_sha = manifest_baseline(source)
    pattern = re.compile(rb'("builtin-baseline"\s*:\s*")([0-9a-f]{40})(")')
    matches = list(pattern.finditer(source))
    if len(matches) != 1 or matches[0][2] != old_sha.encode("ascii"):
        raise ValueError("Expected one vcpkg baseline entry")
    match = matches[0]
    path.write_bytes(source[: match.start(2)] + new_sha.encode("ascii") + source[match.end(2) :])
    print(f"Updated vcpkg baseline to {new_sha}")


def bootstrap_vcpkg(root: Path) -> None:
    baseline = read_vcpkg_baseline(root / "vcpkg.json")
    subprocess.run(
        ["git", "clone", "--filter=tree:0", build.VCPKG_REPO_URL, "vcpkg"],
        cwd=root,
        check=True,
    )
    subprocess.run(["git", "-C", "vcpkg", "checkout", baseline], cwd=root, check=True)
    build._bootstrap_vcpkg(root / "vcpkg", None)


def read_current(root: Path) -> dict[str, str]:
    config = root / "mise.toml"
    with config.open("rb") as stream:
        llvm = tomllib.load(stream)["tools"]["github:llvm/llvm-project"]["version"]
    return {
        "bun": exact_version(current_version(config, "bun")),
        "vcpkg": read_vcpkg_baseline(root / "vcpkg.json"),
        "clang": exact_version(llvm),
    }


def gh_text(*args: str) -> str:
    result = subprocess.run(
        ["gh", *args],
        check=True,
        capture_output=True,
        encoding="utf-8",
    )
    return result.stdout.removesuffix("\n")


def gh_api(path: str, query: str) -> str:
    return gh_text("api", path, "--jq", query)


def release_version(tag: str, prefix: str) -> str:
    if not tag.startswith(prefix):
        raise ValueError("Unexpected tool release tag prefix")
    return exact_version(tag.removeprefix(prefix))


def parse_commit_date(value: str) -> datetime | None:
    if value == "":
        return None
    if not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})", value
    ):
        raise ValueError("Expected an ISO commit date with timezone")
    return datetime.fromisoformat(value)


def fetch_latest(current_sha: str, api=gh_api) -> dict[str, str]:
    current_sha = exact_sha(current_sha)
    bun = release_version(api("repos/oven-sh/bun/releases/latest", ".tag_name"), "bun-v")
    branch = api("repos/microsoft/vcpkg", ".default_branch")
    if not branch or any(part in {"", ".", ".."} for part in branch.split("/")):
        raise ValueError("Missing or invalid vcpkg default branch")
    vcpkg = exact_sha(
        api(f"repos/microsoft/vcpkg/git/refs/heads/{quote(branch, safe='/')}", ".object.sha")
    )
    try:
        date = api(f"repos/microsoft/vcpkg/commits/{current_sha}", ".commit.committer.date")
    except subprocess.CalledProcessError:
        print("Could not determine vcpkg baseline age")
        date = ""
    parse_commit_date(date)
    clang = release_version(
        api(
            "repos/llvm/llvm-project/releases",
            '[.[] | select(.tag_name | startswith("llvmorg-")) | select(.prerelease == false)] | first | .tag_name',
        ),
        "llvmorg-",
    )
    return {"bun": bun, "vcpkg": vcpkg, "clang": clang, "vcpkg_current_date": date}


def validate_versions(versions: dict[str, str]) -> None:
    exact_version(versions["bun"])
    exact_sha(versions["vcpkg"])
    exact_version(versions["clang"])


def compare_versions(
    current: dict[str, str],
    latest: dict[str, str],
    date: str,
    selection: str,
    now: datetime,
) -> dict[str, bool]:
    validate_versions(current)
    validate_versions(latest)
    if selection not in SELECTIONS:
        raise ValueError("Unknown tool selection")
    baseline_date = parse_commit_date(date)
    stale = baseline_date is None or (now - baseline_date).days >= 14
    return {
        "bun": selection in {"all", "bun"} and current["bun"] != latest["bun"],
        "vcpkg": selection in {"all", "vcpkg"} and stale and current["vcpkg"] != latest["vcpkg"],
        "clang": selection in {"all", "clang-format"} and current["clang"] != latest["clang"],
    }


def query_existing_pr(tool: str) -> str:
    return gh_text(
        "pr",
        "list",
        "--search",
        f"head:chore/upgrade-{tool}- is:open",
        "--json",
        "number",
        "--jq",
        ".[0].number // empty",
    )


def existing_pr(tool: str, query=query_existing_pr) -> bool:
    if tool not in {"bun", "vcpkg", "clang-format"}:
        raise ValueError("Unknown upgrade tool")
    number = query(tool)
    if number and not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("Expected an existing PR number")
    if number:
        print(f"PR #{number} already open for {tool}. Skipping.")
    return bool(number)


def write_outputs(values: dict[str, str | bool]) -> None:
    lines = []
    for key, value in values.items():
        text = str(value).lower() if isinstance(value, bool) else value
        if not re.fullmatch(r"[a-z_]+", key) or "\r" in text or "\n" in text:
            raise ValueError("Expected single-line GitHub output values")
        lines.append(f"{key}={text}\n")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8", newline="\n") as output:
        output.writelines(lines)


def versions_from_env(prefix: str) -> dict[str, str]:
    return {tool: os.environ[f"{prefix}_{tool.upper()}"] for tool in TOOLS}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("current", "latest", "compare", "update-vcpkg", "bootstrap-vcpkg"):
        commands.add_parser(action)
    check = commands.add_parser("check-pr")
    check.add_argument("tool", choices=["bun", "vcpkg", "clang-format"])
    args = parser.parse_args()
    if args.action == "update-vcpkg":
        update_vcpkg(ROOT / "vcpkg.json", os.environ["NEW_SHA"])
        return
    if args.action == "bootstrap-vcpkg":
        bootstrap_vcpkg(ROOT)
        return
    if args.action == "current":
        values = read_current(ROOT)
    elif args.action == "latest":
        values = fetch_latest(os.environ["CURRENT_VCPKG"])
    elif args.action == "compare":
        values = compare_versions(
            versions_from_env("CURRENT"),
            versions_from_env("LATEST"),
            os.environ["VCPKG_CURRENT_DATE"],
            os.environ["INPUT_TOOL"],
            datetime.now(UTC),
        )
    else:
        values = {"skip": existing_pr(args.tool)}
    print(values)
    write_outputs(values)


if __name__ == "__main__":
    main()
