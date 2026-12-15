"""Validate the terminal results of jobs required by the CI success gate."""

from __future__ import annotations

import argparse
from collections.abc import Mapping, Sequence

REQUIRED_SUCCESS_JOBS = ("lint-cpp", "lint-frontend", "build-frontend")
BACKEND_JOB = "build-backend"


def validate_ci_results(results: Mapping[str, str], *, backend_required: bool = False) -> list[str]:
    """Return descriptions of results that must fail the aggregate CI gate."""
    failures = [
        f"{job}={results.get(job, 'missing')} (expected success)"
        for job in REQUIRED_SUCCESS_JOBS
        if results.get(job) != "success"
    ]

    backend_result = results.get(BACKEND_JOB, "missing")
    if backend_required and backend_result != "success":
        failures.append(f"{BACKEND_JOB}={backend_result} (expected success)")
    elif backend_result not in {"success", "skipped"}:
        failures.append(f"{BACKEND_JOB}={backend_result} (expected success or skipped)")
    return failures


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frontend-result", help="Validate only the frontend matrix result")
    parser.add_argument("--backend-required", choices=("true", "false"))
    for job in (*REQUIRED_SUCCESS_JOBS, BACKEND_JOB):
        parser.add_argument(f"--{job}")
    args = parser.parse_args(argv)
    supplied = [
        getattr(args, job.replace("-", "_")) for job in (*REQUIRED_SUCCESS_JOBS, BACKEND_JOB)
    ]
    supplied.append(args.backend_required)
    if args.frontend_result is not None:
        if any(value is not None for value in supplied):
            parser.error("--frontend-result cannot be combined with full CI results")
    elif any(value is None for value in supplied):
        parser.error("All CI job results are required")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    if args.frontend_result is not None:
        print(f"Frontend matrix: {args.frontend_result} (expected success)")
        return 0 if args.frontend_result == "success" else 1
    results = {
        job: getattr(args, job.replace("-", "_")) for job in (*REQUIRED_SUCCESS_JOBS, BACKEND_JOB)
    }
    failures = validate_ci_results(results, backend_required=args.backend_required == "true")
    if failures:
        print("CI gate failed:")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print("All required jobs passed or were intentionally skipped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
