"""Observe CMake's AUTO decoding and Ninja prefix generation without MSVC."""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

CASES = {
    "cp932-mismatch": (65001, 932, "83818382"),
    "cp932-matched": (932, 932, "83818382"),
    "ascii-mismatch": (65001, 932, "4e6f7465"),
}

CMAKE_SOURCE = """cmake_minimum_required(VERSION 3.20)
project(PrefixProbe LANGUAGES NONE)
execute_process(
    COMMAND "${PROBE_PYTHON}" -c
        "import sys; sys.stdout.buffer.write(bytes.fromhex('${PROBE_HEX}'))"
    OUTPUT_VARIABLE prefix
    ENCODING AUTO
    COMMAND_ERROR_IS_FATAL ANY
)
file(WRITE "${CMAKE_BINARY_DIR}/decoded-prefix.bin" "${prefix}")
set(CMAKE_CL_SHOWINCLUDES_PREFIX "${prefix}: ")
"""


def console_api() -> ctypes.WinDLL:
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x00000800)
    for name in ("GetConsoleCP", "GetConsoleOutputCP", "GetACP", "GetOEMCP"):
        function = getattr(kernel32, name)
        function.argtypes = []
        function.restype = ctypes.c_uint
    for name in ("SetConsoleCP", "SetConsoleOutputCP"):
        function = getattr(kernel32, name)
        function.argtypes = [ctypes.c_uint]
        function.restype = ctypes.c_int
    return kernel32


def console_pages() -> dict[str, int] | None:
    if os.name != "nt":
        return None
    kernel32 = console_api()
    return {
        "input": kernel32.GetConsoleCP(),
        "output": kernel32.GetConsoleOutputCP(),
        "ansi": kernel32.GetACP(),
        "oem": kernel32.GetOEMCP(),
    }


def file_evidence(path: Path) -> dict[str, object]:
    if not path.is_file():
        return {"exists": False}
    data = path.read_bytes()
    evidence: dict[str, object] = {"exists": True, "size": len(data), "hex": data.hex()}
    if path.name == "rules.ninja":
        marker = b"msvc_deps_prefix = "
        evidence["msvc_deps_prefix_hex"] = next(
            (line[len(marker) :].hex() for line in data.splitlines() if line.startswith(marker)),
            None,
        )
    return evidence


def run_case(name: str, output: Path, cmake: str, ninja: str) -> dict[str, object]:
    input_cp, output_cp, payload_hex = CASES[name]
    record: dict[str, object] = {
        "name": name,
        "status": "error",
        "requested_console": {"input": input_cp, "output": output_cp},
        "producer_stdout_hex": payload_hex,
        "console_before": console_pages(),
    }
    try:
        if os.name == "nt":
            # Only the CREATE_NEW_CONSOLE child calls these setters.
            kernel32 = console_api()
            if not kernel32.SetConsoleCP(input_cp):
                raise ctypes.WinError(ctypes.get_last_error())
            if not kernel32.SetConsoleOutputCP(output_cp):
                raise ctypes.WinError(ctypes.get_last_error())
            actual = console_pages()
            record["console_actual"] = actual
            if actual is None or (actual["input"], actual["output"]) != (input_cp, output_cp):
                raise RuntimeError("The requested console code pages were not applied")
        else:
            record["console_actual"] = None
            record["note"] = "Linux fixture check only; Windows code pages were not applied"

        output.mkdir(parents=True, exist_ok=False)
        source = output / "source"
        source.mkdir()
        (source / "CMakeLists.txt").write_text(CMAKE_SOURCE, encoding="ascii")
        command = [
            cmake,
            "-S",
            str(source),
            "-B",
            str(output / "build"),
            "-G",
            "Ninja",
            f"-DCMAKE_MAKE_PROGRAM:FILEPATH={Path(ninja).as_posix()}",
            f"-DPROBE_PYTHON:FILEPATH={Path(sys.executable).as_posix()}",
            f"-DPROBE_HEX:STRING={payload_hex}",
            "-DCMAKE_TOOLCHAIN_FILE:FILEPATH=",
        ]
        record["command"] = command
        result = subprocess.run(command, capture_output=True, timeout=45, check=False)
        record.update(
            status="completed",
            returncode=result.returncode,
            stdout_hex=result.stdout.hex(),
            stderr_hex=result.stderr.hex(),
            stdout_utf8=result.stdout.decode("utf-8", errors="replace"),
            stderr_utf8=result.stderr.decode("utf-8", errors="replace"),
            files={
                relative: file_evidence(output / "build" / relative)
                for relative in ("decoded-prefix.bin", "build.ninja", "CMakeFiles/rules.ninja")
            },
        )
        ninja_command = [ninja, "-C", str(output / "build"), "-t", "recompact"]
        recompact = subprocess.run(ninja_command, capture_output=True, timeout=15, check=False)
        record["ninja_recompact"] = {
            "command": ninja_command,
            "returncode": recompact.returncode,
            "stdout_hex": recompact.stdout.hex(),
            "stderr_hex": recompact.stderr.hex(),
            "stderr_utf8": recompact.stderr.decode("utf-8", errors="replace"),
        }
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        record["status"] = "error"
        record["error"] = f"{type(error).__name__}: {error}"
    return record


def resolve_tool(command: str, expected: str) -> dict[str, str]:
    binary = shutil.which(command)
    if binary is None:
        raise RuntimeError(f"Tool not found: {command}")
    binary = str(Path(binary).resolve())
    result = subprocess.run([binary, "--version"], capture_output=True, timeout=10, check=True)
    first_line = result.stdout.decode("ascii", errors="replace").splitlines()[0]
    if first_line != expected:
        raise RuntimeError(f"Expected {expected!r}, got {first_line!r}")
    return {"path": binary, "version": first_line}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cmake", default="cmake")
    parser.add_argument("--ninja", default="ninja")
    parser.add_argument("--child-case", choices=CASES, help=argparse.SUPPRESS)
    options = parser.parse_args()
    output = options.output.resolve()
    if options.child_case:
        record = run_case(options.child_case, output, options.cmake, options.ninja)
        print(json.dumps(record, ensure_ascii=True))
        return 0 if record["status"] == "completed" else 2

    output.mkdir(parents=True, exist_ok=False)
    report: dict[str, object] = {
        "platform": sys.platform,
        "python": sys.version,
        "parent_console_before": console_pages(),
        "cases": [],
        "rules_write_failure_reproduced": None,
        "ninja_include_failure_reproduced": None,
    }
    records = []
    try:
        cmake = resolve_tool(options.cmake, "cmake version 4.4.3")
        ninja = resolve_tool(options.ninja, "1.13.2")
        report["tools"] = {"cmake": cmake, "ninja": ninja}
        for name in CASES:
            if os.name == "nt":
                startup = subprocess.STARTUPINFO()
                startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startup.wShowWindow = subprocess.SW_HIDE
                child = subprocess.run(
                    [
                        sys.executable,
                        str(Path(__file__).resolve()),
                        "--child-case",
                        name,
                        "--output",
                        str(output / name),
                        "--cmake",
                        cmake["path"],
                        "--ninja",
                        ninja["path"],
                    ],
                    creationflags=subprocess.CREATE_NEW_CONSOLE,
                    startupinfo=startup,
                    capture_output=True,
                    timeout=60,
                    check=False,
                )
                if child.returncode not in (0, 2) or not child.stdout:
                    raise RuntimeError(
                        f"Child {name} failed: exit={child.returncode}, stderr={child.stderr!r}"
                    )
                record = json.loads(child.stdout)
            else:
                record = run_case(name, output / name, cmake["path"], ninja["path"])
            records.append(record)
            print(f"{name}: status={record['status']}, cmake_exit={record.get('returncode')}")
            print(
                json.dumps(
                    {
                        "console_actual": record.get("console_actual"),
                        "decoded_prefix_hex": record.get("files", {})
                        .get("decoded-prefix.bin", {})
                        .get("hex"),
                        "build_exists": record.get("files", {})
                        .get("build.ninja", {})
                        .get("exists"),
                        "rules_exists": record.get("files", {})
                        .get("CMakeFiles/rules.ninja", {})
                        .get("exists"),
                        "rules_prefix_hex": record.get("files", {})
                        .get("CMakeFiles/rules.ninja", {})
                        .get("msvc_deps_prefix_hex"),
                    }
                )
            )
            if record.get("stderr_utf8"):
                print(record["stderr_utf8"])
            if record.get("ninja_recompact"):
                print(f"Ninja recompact exit: {record['ninja_recompact']['returncode']}")
                print(record["ninja_recompact"]["stderr_utf8"])
            if record.get("error"):
                print(record["error"])
        report["cases"] = records
        report["parent_console_after"] = console_pages()
        report["execution_complete"] = (
            all(record["status"] == "completed" for record in records)
            and report["parent_console_before"] == report["parent_console_after"]
        )
        if report["execution_complete"]:
            failed, matched, ascii_case = records

            def has_prefix(record: dict[str, object], expected_hex: str) -> bool:
                files = record["files"]
                return (
                    record["returncode"] == 0
                    and files["build.ninja"]["exists"]
                    and files["CMakeFiles/rules.ninja"].get("msvc_deps_prefix_hex") == expected_hex
                )

            if os.name == "nt":
                report["rules_write_failure_reproduced"] = (
                    failed["files"]["build.ninja"]["exists"]
                    and not failed["files"]["CMakeFiles/rules.ninja"]["exists"]
                    and failed["files"]["decoded-prefix.bin"].get("hex") == "83818382"
                    and matched["files"]["decoded-prefix.bin"].get("hex") == "e383a1e383a2"
                    and has_prefix(matched, "838183823a20")
                    and has_prefix(ascii_case, "4e6f74653a20")
                )
                report["ninja_include_failure_reproduced"] = (
                    report["rules_write_failure_reproduced"]
                    and failed["ninja_recompact"]["returncode"] != 0
                    and "rules.ninja" in failed["ninja_recompact"]["stderr_utf8"]
                    and matched["ninja_recompact"]["returncode"] == 0
                    and ascii_case["ninja_recompact"]["returncode"] == 0
                )
            else:
                report["linux_fixture_verified"] = all(
                    has_prefix(record, CASES[record["name"]][2] + "3a20") for record in records
                )
                report["execution_complete"] = report["linux_fixture_verified"]
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        report["cases"] = records
        report["execution_complete"] = False
        report["error"] = f"{type(error).__name__}: {error}"
    (output / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Evidence: {output / 'results.json'}")
    print(f"Rules write failure reproduced: {report['rules_write_failure_reproduced']}")
    print(f"Ninja include failure reproduced: {report['ninja_include_failure_reproduced']}")
    return 0 if report["execution_complete"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
