"""Exercise production compiler initialization with real CMake, Ninja and compilers."""

import ctypes
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from _lib.windows_environment import WindowsMsvcEnvironment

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


def _write_probe(source: Path, checks: str = "", *, before_project: str = "") -> None:
    """Execute the real preamble and project(), excluding application dependencies."""
    production = (ROOT / "CMakeLists.txt").read_text(encoding="utf-8")
    project = re.search(r"(?im)^\s*project\s*\([^)]*\)", production)
    assert project is not None, "CMakeLists.txt must initialize the project"
    source.mkdir()
    (source / "CMakeLists.txt").write_text(
        production[: project.start()]
        + before_project
        + production[project.start() : project.end()]
        + "\n"
        + checks,
        encoding="utf-8",
    )


def _configure(
    source: Path,
    toolchain: dict[str, str],
    *arguments: str,
    env: dict[str, str] | None = None,
    isolated_console: bool = False,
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
        env=env,
        creationflags=subprocess.CREATE_NEW_CONSOLE if isolated_console else 0,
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


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows and installed VS 2026")
def test_msvc_prefix_and_header_dependencies_with_mismatched_console_code_pages(
    tmp_path: Path, toolchain: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Contract: compiler diagnostics use one language throughout configure and build.
    # Expected: the real prefix is ASCII and a header edit changes the built program.
    # Verification: configure has private input/output code pages 65001/932; both
    # build phases reuse the production provider's environment without a clean.
    # An English-only installation does not reproduce the original Japanese failure.
    monkeypatch.setenv("VSLANG", "1041")
    env = WindowsMsvcEnvironment().activate()
    normalized = {key.upper(): value for key, value in env.items()}
    assert normalized["VSLANG"] == "1033"
    compiler = shutil.which("cl.exe", path=normalized["PATH"])
    assert compiler is not None
    native_tools = toolchain | {"c": compiler, "cxx": compiler}
    kernel32 = ctypes.WinDLL("kernel32", winmode=0x00000800)
    parent_code_pages = (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP())
    source = tmp_path / "source"
    _write_probe(
        source,
        "add_executable(header_probe main.cpp)\n",
        before_project="""
execute_process(
    COMMAND "${PROBE_PYTHON}" -c [=[
import ctypes
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
assert kernel32.SetConsoleCP(65001), ctypes.get_last_error()
assert kernel32.SetConsoleOutputCP(932), ctypes.get_last_error()
assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == (65001, 932)
]=]
    COMMAND_ERROR_IS_FATAL ANY
)
""",
    )
    (source / "main.cpp").write_text(
        '#include "value.h"\nint main() { return PROBE_VALUE; }\n', encoding="ascii"
    )
    result = _configure(
        source,
        native_tools,
        f"-DPROBE_PYTHON:FILEPATH={Path(sys.executable).as_posix()}",
        "-DCMAKE_CXX_SCAN_FOR_MODULES:BOOL=OFF",
        env=env,
        isolated_console=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    build = tmp_path / "build"
    metadata = next(build.glob("CMakeFiles/*/CMakeCXXCompiler.cmake")).read_bytes()
    prefix = re.search(rb'set\(CMAKE_CXX_CL_SHOWINCLUDES_PREFIX "([^"]+)"\)', metadata)
    assert prefix is not None, metadata
    assert prefix[1].strip() == b"Note: including file:", prefix[1].hex()
    assert (build / "CMakeFiles/rules.ninja").is_file()
    executable = build / "header_probe.exe"
    header = source / "value.h"
    for expected in (1, 2):
        header.write_text(f"#define PROBE_VALUE {expected}\n", encoding="ascii")
        if executable.exists():
            # Make the edit newer than the outputs even on coarse file timestamps.
            changed = executable.stat().st_mtime_ns + 2_000_000_000
            os.utime(header, ns=(changed, changed))
        result = subprocess.run(
            [native_tools["cmake"], "--build", str(build), "--target", "header_probe"],
            env=env,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            creationflags=subprocess.CREATE_NEW_CONSOLE,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        program = subprocess.run(
            [str(executable)], env=env, capture_output=True, timeout=10, check=False
        )
        assert program.returncode == expected, program.stdout + program.stderr
    assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == parent_code_pages
    assert os.environ["VSLANG"] == "1041"
