"""Exercise production compiler initialization with real CMake, Ninja and compilers."""

import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def toolchain() -> dict[str, str]:
    """Skip absent native tools locally; require the pinned versions in CI."""
    names = {
        "cmake": "cmake",
        "ninja": "ninja",
        "c": "cl" if os.name == "nt" else "cc",
        "cxx": "cl" if os.name == "nt" else "c++",
    }
    binaries = {name: shutil.which(command) for name, command in names.items()}
    missing = [names[name] for name, binary in binaries.items() if binary is None]
    required = os.environ.get("VELOCITYDB_TEST_CMAKE") == "1"
    if missing:
        reason = f"compiler detection requires tools on PATH: {', '.join(missing)}"
        if required:
            pytest.fail(reason)
        pytest.skip(reason)

    installed = {name: binary for name, binary in binaries.items() if binary is not None}
    versions = tomllib.loads((ROOT / "mise.toml").read_text(encoding="utf-8"))["tools"]
    for name in ("cmake", "ninja"):
        result = subprocess.run(
            [installed[name], "--version"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=True,
        )
        actual = result.stdout.splitlines()[0]
        expected = f"cmake version {versions[name]}" if name == "cmake" else versions[name]
        if actual != expected:
            reason = f"compiler detection requires {name} {versions[name]}, found {actual!r}"
            if required:
                pytest.fail(reason)
            pytest.skip(reason)
    return installed


def _write_probe(source: Path, checks: str = "") -> None:
    """Execute the real preamble and project(), excluding application dependencies."""
    production = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
    project = re.search(r"(?im)^\s*project\s*\([^)]*\)", production)
    assert project is not None, "CMakeLists.txt must initialize the project"
    source.mkdir()
    (source / "CMakeLists.txt").write_text(
        production[: project.end()] + "\n" + checks, encoding="utf-8"
    )


def _configure(
    source: Path, toolchain: dict[str, str], *arguments: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            toolchain["cmake"],
            "-S",
            str(source),
            "-B",
            str(source.parent / "build"),
            "-G",
            "Ninja",
            f"-DCMAKE_MAKE_PROGRAM:FILEPATH={Path(toolchain['ninja']).as_posix()}",
            f"-DCMAKE_C_COMPILER:FILEPATH={Path(toolchain['c']).as_posix()}",
            f"-DCMAKE_CXX_COMPILER:FILEPATH={Path(toolchain['cxx']).as_posix()}",
            "-DCMAKE_CXX_STANDARD:STRING=23",
            # The probe tests compiler initialization, without vcpkg or downloads.
            "-DCMAKE_TOOLCHAIN_FILE:FILEPATH=",
            *arguments,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


def test_detects_native_c_and_cxx_abi_and_features(
    tmp_path: Path, toolchain: dict[str, str]
) -> None:
    # Contract: project initialization retains CMake's native compiler detection.
    # Expected: both languages report ABI, pointer size and usable standard features.
    # Verification: real configure asserts the detected values after enabling C.
    source = tmp_path / "source"
    _write_probe(
        source,
        """
enable_language(C)
foreach(language IN ITEMS C CXX)
    if(NOT CMAKE_${language}_ABI_COMPILED)
        message(FATAL_ERROR "CMake did not determine ${language} ABI")
    endif()
    if(NOT CMAKE_${language}_SIZEOF_DATA_PTR GREATER 0)
        message(FATAL_ERROR "CMake did not determine ${language} pointer size")
    endif()
endforeach()
add_library(compiler_features INTERFACE)
target_compile_features(compiler_features INTERFACE c_std_99 cxx_std_23)
""",
    )

    result = _configure(source, toolchain)

    assert result.returncode == 0, result.stdout + result.stderr


def test_rejects_a_compiler_configuration_that_cannot_link(
    tmp_path: Path, toolchain: dict[str, str]
) -> None:
    # Contract: an unusable linker configuration fails during compiler detection.
    # Expected: configure fails before returning from the production project().
    # Verification: the real linker reports a deliberately absent input library.
    source = tmp_path / "source"
    _write_probe(source)
    missing_library = tmp_path / "missing-compiler-probe-library.lib"

    result = _configure(
        source, toolchain, f'-DCMAKE_EXE_LINKER_FLAGS:STRING="{missing_library.as_posix()}"'
    )

    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert missing_library.name in output, output
