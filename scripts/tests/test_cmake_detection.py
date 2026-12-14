"""Exercise production compiler initialization with real CMake, Ninja and compilers."""

import ctypes
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
from _lib import utils, windows_environment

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
    source: Path,
    toolchain: dict[str, str],
    *arguments: str,
    env: dict[str, str] | None = None,
    build_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            toolchain["cmake"],
            "-S",
            str(source),
            "-B",
            str(build_dir or source.parent / "build"),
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


def _build_probe(build: Path, target: str, tools: dict[str, str], env: dict[str, str]) -> str:
    output = io.StringIO()
    success, error = utils.run_command(
        [tools["cmake"], "--build", str(build), "--target", target],
        "Build console encoding probe",
        env=env,
        out=output,
    )
    assert success, output.getvalue() + error
    return output.getvalue()


def _check_header_rebuild(root: Path, tools: dict[str, str], env: dict[str, str]) -> None:
    source = root / "source"
    _write_probe(source, "add_executable(header_probe main.cpp)\n")
    (source / "main.cpp").write_text(
        '#include "value.h"\nint main() { return PROBE_VALUE; }\n', encoding="ascii"
    )
    result = _configure(source, tools, "-DCMAKE_CXX_SCAN_FOR_MODULES:BOOL=OFF", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    build = root / "build"
    metadata = next(build.glob("CMakeFiles/*/CMakeCXXCompiler.cmake")).read_bytes()
    prefix = re.search(rb'set\(CMAKE_CXX_CL_SHOWINCLUDES_PREFIX "([^"]+)"\)', metadata)
    assert prefix is not None, metadata
    assert prefix[1].decode("utf-8").strip()
    assert (build / "CMakeFiles/rules.ninja").is_file()
    executable = build / "header_probe.exe"
    header = source / "value.h"
    for expected in (1, 2):
        header.write_text(f"#define PROBE_VALUE {expected}\n", encoding="ascii")
        if executable.exists():
            # Make the edit newer than the outputs even on coarse file timestamps.
            changed = executable.stat().st_mtime_ns + 2_000_000_000
            os.utime(header, ns=(changed, changed))
        _build_probe(build, "header_probe", tools, env)
        program = subprocess.run(
            [str(executable)], env=env, capture_output=True, timeout=10, check=False
        )
        assert program.returncode == expected, program.stdout + program.stderr


def _write_localized_probe(source: Path) -> None:
    source.mkdir()
    # This controlled producer models code-page-sensitive output; it is not MSVC.
    # It retains Japanese text and encodes with its own console's actual output CP.
    (source / "producer.py").write_text(
        """import ctypes
import sys
from pathlib import Path

code_page = ctypes.WinDLL("kernel32", winmode=0x00000800).GetConsoleOutputCP()
if not code_page:
    raise RuntimeError("The producer did not inherit the worker's private console")
encoding = f"cp{code_page}"
if sys.argv[1] == "prefix":
    data = "メモ".encode(encoding)
    Path(sys.argv[2]).write_bytes(data)
    sys.stdout.buffer.write(data)
else:
    sys.stdout.buffer.write("日本語の標準出力\\n".encode(encoding))
    sys.stderr.buffer.write("日本語の標準エラー\\n".encode(encoding))
""",
        encoding="utf-8",
    )
    (source / "CMakeLists.txt").write_text(
        """cmake_minimum_required(VERSION 3.20)
project(ConsoleEncodingProbe LANGUAGES NONE)
execute_process(
    COMMAND "${PROBE_PYTHON}" "${CMAKE_CURRENT_SOURCE_DIR}/producer.py"
            prefix "${CMAKE_BINARY_DIR}/raw-prefix.bin"
    OUTPUT_VARIABLE prefix
    ENCODING AUTO
    COMMAND_ERROR_IS_FATAL ANY
)
file(WRITE "${CMAKE_BINARY_DIR}/decoded-prefix.bin" "${prefix}")
set(CMAKE_CL_SHOWINCLUDES_PREFIX "${prefix}: ")
add_custom_target(diagnostics
    COMMAND "${PROBE_PYTHON}" "${CMAKE_CURRENT_SOURCE_DIR}/producer.py" diagnostics
    VERBATIM
)
""",
        encoding="ascii",
    )


def _check_localized_prefix(
    source: Path, build: Path, tools: dict[str, str], env: dict[str, str], *, repaired: bool
) -> None:
    result = _configure(
        source,
        tools,
        f"-DPROBE_PYTHON:FILEPATH={Path(sys.executable).as_posix()}",
        env=env,
        build_dir=build,
    )
    expected = "メモ".encode("utf-8" if repaired else "cp932")
    assert (build / "raw-prefix.bin").read_bytes() == expected
    assert (build / "decoded-prefix.bin").read_bytes() == expected
    assert (build / "build.ninja").is_file(), result.stdout + result.stderr
    rules = build / "CMakeFiles/rules.ninja"
    assert rules.is_file() == repaired, result.stdout + result.stderr
    ninja = subprocess.run(
        [tools["ninja"], "-C", str(build), "-t", "recompact"],
        env=env,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if not repaired:
        # This standalone configure can exit zero after discarding the rules stream.
        # Require the real Ninja parser to reject the resulting manifest.
        assert ninja.returncode != 0 and b"rules.ninja" in ninja.stderr, ninja.stderr
        return
    assert result.returncode == 0, result.stdout + result.stderr
    assert b"msvc_deps_prefix = " + expected + b": " in rules.read_bytes()
    assert ninja.returncode == 0, ninja.stderr
    output = _build_probe(build, "diagnostics", tools, env)
    assert "日本語の標準出力" in output and "日本語の標準エラー" in output, output


def _windows_encoding_worker(root: Path, tools: dict[str, str]) -> None:
    env = windows_environment.WindowsMsvcEnvironment().activate()
    normalized = {key.upper(): value for key, value in env.items()}
    assert normalized["VSLANG"] == "1041"
    compiler = shutil.which("cl.exe", path=normalized["PATH"])
    assert compiler is not None
    tools = tools | {"c": compiler, "cxx": compiler}
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True, winmode=0x00000800)
    original = (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP())
    assert all(original), "The worker requires its own console"
    try:
        if not kernel32.SetConsoleCP(65001) or not kernel32.SetConsoleOutputCP(932):
            raise ctypes.WinError(ctypes.get_last_error())
        assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == (65001, 932)
        source = root / "localized"
        _write_localized_probe(source)
        _check_localized_prefix(source, root / "unscoped", tools, env, repaired=False)
        with windows_environment.msvc_console_encoding():
            _check_localized_prefix(source, root / "scoped", tools, env, repaired=True)
            _check_header_rebuild(root, tools, env)
        assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == (65001, 932)
        assert os.environ["VSLANG"] == env["VSLANG"] == "1041"
    finally:
        restored_input = kernel32.SetConsoleCP(original[0])
        restored_output = kernel32.SetConsoleOutputCP(original[1])
        if not restored_input or not restored_output:
            raise ctypes.WinError(ctypes.get_last_error())
    assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == original


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows and installed VS 2026")
def test_console_scope_preserves_localized_output_and_header_dependencies(
    tmp_path: Path, toolchain: dict[str, str]
) -> None:
    # Contract: scoped encoding preserves Japanese output, dependency tracking and
    # the caller's language/code pages without requiring English compiler resources.
    # Verification: controlled Japanese output demonstrates the CMake/Ninja failure
    # and recovery; real MSVC separately proves header edits change the executable.
    # An English-only runner does not reproduce a Japanese MSVC installation.
    kernel32 = ctypes.WinDLL("kernel32", winmode=0x00000800)
    parent_code_pages = (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP())
    child_env = os.environ | {"VSLANG": "1041", "PYTHONPATH": str(ROOT / "scripts")}
    result = subprocess.run(
        [sys.executable, str(Path(__file__).resolve()), str(tmp_path), json.dumps(toolchain)],
        env=child_env,
        creationflags=subprocess.CREATE_NEW_CONSOLE,
        capture_output=True,
        timeout=180,
        check=False,
    )
    assert (kernel32.GetConsoleCP(), kernel32.GetConsoleOutputCP()) == parent_code_pages
    assert result.returncode == 0, (result.stdout + result.stderr).decode("utf-8", errors="replace")


if __name__ == "__main__":
    _windows_encoding_worker(Path(sys.argv[1]), json.loads(sys.argv[2]))
