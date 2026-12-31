"""Contract for the two benchmark configure steps."""

import re
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2]


def test_workflow_passes_build_type_as_data_to_the_shared_configure_command():
    workflow = (ROOT / ".github/workflows/bench.yml").read_text(encoding="utf-8")
    steps = re.findall(
        r"      - name: Configure CMake\n(.*?)(?=\n      - name:|\Z)", workflow, re.S
    )
    assert len(steps) == 2
    for step in steps:
        assert re.search(r"env:\n\s+BUILD_TYPE: \$\{\{ inputs\.build_type \}\}", step)
        assert re.search(
            r"run: uv run --locked --no-dev python -m scripts\.configure_bench\s*$", step
        )


@pytest.mark.parametrize("build_type", ["Release", "Debug"])
def test_configure_preserves_exact_cmake_arguments(monkeypatch, build_type):
    from scripts import configure_bench

    run = Mock()
    monkeypatch.setattr(configure_bench.subprocess, "run", run)
    monkeypatch.setenv("BUILD_TYPE", build_type)
    configure_bench.main()
    run.assert_called_once_with(
        [
            "cmake",
            "-B",
            "build",
            "-G",
            "Ninja",
            f"-DCMAKE_BUILD_TYPE={build_type}",
            "-DBUILD_TESTS=ON",
            "-DCMAKE_CXX_COMPILER_LAUNCHER=ccache",
            "-DCMAKE_C_COMPILER_LAUNCHER=ccache",
        ],
        cwd=ROOT,
        check=True,
    )


@pytest.mark.parametrize(
    "build_type", ["", "release", "RelWithDebInfo", " Release ", "Debug Release"]
)
def test_invalid_build_type_stops_before_cmake(monkeypatch, build_type):
    from scripts import configure_bench

    run = Mock()
    monkeypatch.setattr(configure_bench.subprocess, "run", run)
    monkeypatch.setenv("BUILD_TYPE", build_type)
    with pytest.raises(ValueError, match="Release or Debug"):
        configure_bench.main()
    run.assert_not_called()


def test_missing_build_type_stops_before_cmake(monkeypatch):
    from scripts import configure_bench

    run = Mock()
    monkeypatch.setattr(configure_bench.subprocess, "run", run)
    monkeypatch.delenv("BUILD_TYPE", raising=False)
    with pytest.raises(ValueError, match="Release or Debug"):
        configure_bench.main()
    run.assert_not_called()


def test_configure_failure_propagates(monkeypatch):
    from scripts import configure_bench

    run = Mock(side_effect=subprocess.CalledProcessError(1, ["cmake"]))
    monkeypatch.setattr(configure_bench.subprocess, "run", run)
    monkeypatch.setenv("BUILD_TYPE", "Release")
    with pytest.raises(subprocess.CalledProcessError):
        configure_bench.main()
