"""VS 2026 selection and the shared local/CI environment boundary."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import setup_msvc_ci
from _lib import utils as command_utils
from _lib import windows_environment as utils


@pytest.fixture
def installation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(utils, "program_files_x86", lambda: tmp_path / "installer-root")
    vswhere = tmp_path / "installer-root/Microsoft Visual Studio/Installer/vswhere.exe"
    vswhere.parent.mkdir(parents=True)
    vswhere.touch()
    root = tmp_path / "Custom & Tools/BuildTools"
    vcvars = root / "VC/Auxiliary/Build/vcvars64.bat"
    vcvars.parent.mkdir(parents=True)
    vcvars.touch()
    return root


def discovery(root: Path, version: str = "18.10.12201.205", preview: bool = False) -> str:
    return json.dumps(
        [{"installationPath": str(root), "installationVersion": version, "isPrerelease": preview}]
    )


def test_selects_latest_stable_cpp_installation(installation: Path) -> None:
    with patch.object(utils.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, discovery(installation), "")
        output = io.StringIO()
        assert utils.find_vcvars(out=output) == installation / "VC/Auxiliary/Build/vcvars64.bat"
    command = run.call_args.args[0]
    assert command[command.index("-version") + 1] == "[18.0,19.0)"
    assert (
        command[command.index("-requires") + 1]
        == "Microsoft.VisualStudio.Component.VC.Tools.x86.x64"
    )
    assert command[command.index("-products") + 1] == "*"
    assert "-latest" in command
    assert "-prerelease" not in command
    assert run.call_args.kwargs["check"]
    assert run.call_args.kwargs["encoding"] == "utf-8-sig"
    assert "18.10.12201.205" in output.getvalue()


@pytest.mark.parametrize(
    "version,preview", [("17.14.0", False), ("19.0.0", False), ("18.11.0", True)]
)
def test_rejects_old_future_and_preview_installations(
    installation: Path, version: str, preview: bool
) -> None:
    result = subprocess.CompletedProcess([], 0, discovery(installation, version, preview), "")
    with (
        patch.object(utils.subprocess, "run", return_value=result),
        pytest.raises(RuntimeError, match="unsupported"),
    ):
        utils.find_vcvars()


def test_no_matching_installation_has_no_path_fallback(installation: Path) -> None:
    result = subprocess.CompletedProcess([], 0, "[]", "")
    with patch.object(utils.subprocess, "run", return_value=result):
        assert utils.find_vcvars() is None


def test_missing_vswhere_does_not_search_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(utils, "program_files_x86", lambda: tmp_path)
    with patch.object(utils.subprocess, "run") as run:
        assert utils.find_vcvars() is None
        run.assert_not_called()


def test_missing_batch_file_is_rejected(installation: Path) -> None:
    (installation / "VC/Auxiliary/Build/vcvars64.bat").unlink()
    result = subprocess.CompletedProcess([], 0, discovery(installation), "")
    with patch.object(utils.subprocess, "run", return_value=result):
        assert utils.find_vcvars() is None


def test_vswhere_failure_is_not_treated_as_missing_installation(installation: Path) -> None:
    with (
        patch.object(
            utils.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "vswhere")
        ),
        pytest.raises(subprocess.CalledProcessError),
    ):
        utils.find_vcvars()


def test_batch_path_is_data_and_environment_values_keep_equals(installation: Path) -> None:
    vcvars = installation / "VC/Auxiliary/Build/vcvars64.bat"
    result = subprocess.CompletedProcess(
        [], 0, "VisualStudioVersion=18.0\nVCToolsVersion=14.51\nVALUE=a=b\n", ""
    )
    with (
        patch.object(utils, "find_vcvars", return_value=vcvars),
        patch.object(utils.subprocess, "run", return_value=result) as run,
    ):
        env = utils.WindowsMsvcEnvironment().activate(out=io.StringIO())
    assert str(vcvars) not in run.call_args.args[0]
    assert run.call_args.kwargs["env"]["VELOCITYDB_VCVARS"] == str(vcvars)
    assert "DisableDelayedExpansion" in run.call_args.args[0]
    assert "call " not in run.call_args.args[0].lower()
    assert env["VALUE"] == "a=b"
    assert "VELOCITYDB_VCVARS" not in env


def test_failed_batch_stops(installation: Path) -> None:
    with (
        patch.object(utils, "find_vcvars", return_value=installation),
        patch.object(
            utils.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "")
        ),
        pytest.raises(RuntimeError, match="Failed to activate"),
    ):
        utils.WindowsMsvcEnvironment().activate(out=io.StringIO())


@pytest.mark.parametrize("reported_language", ["", "VSLANG=1041\n", "vSlAnG=1041\n"])
def test_msvc_child_preserves_the_selected_diagnostic_language(
    installation: Path, monkeypatch: pytest.MonkeyPatch, reported_language: str
) -> None:
    # Contract: selecting a compiler must not require another diagnostic language pack.
    # Expected: the child retains vcvars' language, with one canonical environment key.
    # Verification: activate the real provider with only the external vcvars output stubbed;
    # the returned environment preserves the language and the caller's setting is untouched.
    monkeypatch.setenv("VSLANG", "1041")
    result = subprocess.CompletedProcess(
        [], 0, f"VisualStudioVersion=18.0\nVCToolsVersion=14.52\n{reported_language}", ""
    )
    with (
        patch.object(utils, "find_vcvars", return_value=installation / "vcvars64.bat"),
        patch.object(utils.subprocess, "run", return_value=result),
    ):
        environment = utils.WindowsMsvcEnvironment().activate(out=io.StringIO())

    expected = {"VSLANG": "1041"} if reported_language else {}
    assert {key: value for key, value in environment.items() if key.upper() == "VSLANG"} == expected
    assert os.environ["VSLANG"] == "1041"


@pytest.fixture
def console_api(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[dict[str, int], set[tuple[str, int]], Mock]:
    """Model the Win32 boundary while keeping all process-global state untouched."""
    state = {"input": 932, "output": 437}
    failures: set[tuple[str, int]] = set()

    def set_page(kind: str, code_page: int) -> bool:
        if (kind, code_page) in failures:
            return False
        state[kind] = code_page
        return True

    api = Mock()
    api.GetConsoleCP.side_effect = lambda: state["input"]
    api.GetConsoleOutputCP.side_effect = lambda: state["output"]
    api.SetConsoleCP.side_effect = lambda value: set_page("input", value)
    api.SetConsoleOutputCP.side_effect = lambda value: set_page("output", value)
    monkeypatch.setattr(utils, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(utils.ctypes, "WinDLL", Mock(return_value=api), raising=False)
    monkeypatch.setattr(utils.ctypes, "get_last_error", lambda: 5, raising=False)
    return state, failures, api


@pytest.mark.parametrize("original", [(65001, 932), (932, 65001), (932, 437), (65001, 65001)])
def test_console_scope_uses_utf8_and_restores_each_original_code_page(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock],
    original: tuple[int, int],
) -> None:
    state, _, api = console_api
    state.update(input=original[0], output=original[1])

    with utils.msvc_console_encoding(out=io.StringIO()):
        assert state == {"input": 65001, "output": 65001}

    assert state == {"input": original[0], "output": original[1]}
    if original == (65001, 65001):
        api.SetConsoleCP.assert_not_called()
        api.SetConsoleOutputCP.assert_not_called()


@pytest.mark.parametrize("error", [RuntimeError("configure failed"), KeyboardInterrupt()])
def test_console_scope_restores_after_an_exception(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock], error: BaseException
) -> None:
    state, _, _ = console_api
    with pytest.raises(type(error)) as caught, utils.msvc_console_encoding(out=io.StringIO()):
        assert state == {"input": 65001, "output": 65001}
        raise error

    assert caught.value is error
    assert state == {"input": 932, "output": 437}


@pytest.mark.parametrize("failed_page", ["input", "output"])
def test_console_setup_failure_restores_changes_before_entering_the_scope(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock], failed_page: str
) -> None:
    state, failures, _ = console_api
    failures.add((failed_page, 65001))
    entered = False

    with pytest.raises(OSError), utils.msvc_console_encoding(out=io.StringIO()):
        entered = True

    assert not entered
    assert state == {"input": 932, "output": 437}


@pytest.mark.parametrize("failed_page", ["input", "output"])
def test_console_restore_failure_still_restores_the_other_code_page(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock], failed_page: str
) -> None:
    state, failures, _ = console_api
    failures.add((failed_page, state[failed_page]))

    with pytest.raises(OSError, match="restore"), utils.msvc_console_encoding(out=io.StringIO()):
        assert state == {"input": 65001, "output": 65001}

    expected = {"input": 932, "output": 437}
    expected[failed_page] = 65001
    assert state == expected


def test_console_scope_without_a_console_does_not_call_setters(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock],
) -> None:
    state, _, api = console_api
    state.update(input=0, output=0)
    with utils.msvc_console_encoding(out=io.StringIO()):
        assert state == {"input": 0, "output": 0}
    api.SetConsoleCP.assert_not_called()
    api.SetConsoleOutputCP.assert_not_called()


@pytest.mark.parametrize("original", [(0, 932), (932, 0)])
def test_console_scope_rejects_a_partial_code_page_read(
    console_api: tuple[dict[str, int], set[tuple[str, int]], Mock], original: tuple[int, int]
) -> None:
    state, _, api = console_api
    state.update(input=original[0], output=original[1])
    entered = False
    with pytest.raises(OSError), utils.msvc_console_encoding(out=io.StringIO()):
        entered = True
    assert not entered
    assert state == {"input": original[0], "output": original[1]}
    api.SetConsoleCP.assert_not_called()
    api.SetConsoleOutputCP.assert_not_called()


def test_console_scope_on_other_platforms_does_not_load_windows_apis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(utils, "os", SimpleNamespace(name="posix"))
    with (
        patch.object(utils.ctypes, "WinDLL", create=True) as loader,
        utils.msvc_console_encoding(out=io.StringIO()),
    ):
        pass
    loader.assert_not_called()


def test_ci_exports_only_changed_values(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "github-env"
    monkeypatch.setenv("GITHUB_ENV", str(target))
    monkeypatch.setenv("UNCHANGED", "keep")
    monkeypatch.setenv("IMAGEVERSION", "20260907.1")
    monkeypatch.setenv("VCTOOLSVERSION", "14.51")
    with patch.object(
        utils.WindowsMsvcEnvironment,
        "activate",
        return_value={"UNCHANGED": "keep", "LIB": "x=y", "VCToolsVersion": "14.51"},
    ):
        setup_msvc_ci.main(utils.WindowsMsvcEnvironment())
    lines = target.read_text().splitlines()
    assert "UNCHANGED" not in target.read_text()
    assert lines[0] == f"LIB<<{lines[2]}"
    assert lines[1] == "x=y"
    assert "vs2026-20260907.1-14.51" in lines


def test_commands_resolve_from_child_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    compiler = tmp_path / "cl.exe"
    compiler.write_text("stub")
    compiler.chmod(0o755)
    monkeypatch.setenv("PATH", "")
    env = {"PATH": str(tmp_path)}
    with patch.object(command_utils.subprocess, "run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, "", "")
        assert command_utils.run_command(["cl.exe", "/nologo"], "Compiler", env=env)[0]
    assert Path(run.call_args.args[0][0]) == compiler
    assert run.call_args.kwargs["env"]["PATH"] == str(tmp_path)
    assert os.environ["PATH"] == ""


def test_missing_child_tool_does_not_use_parent_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    compiler = tmp_path / "cl.exe"
    compiler.write_text("stub")
    compiler.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    with patch.object(command_utils.subprocess, "run") as run:
        success, message = command_utils.run_command(["cl.exe"], "Compiler", env={"PATH": ""})
    assert not success
    assert message == "Command not found: cl.exe"
    run.assert_not_called()


def test_windows_environment_merge_keeps_child_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "parent")
    merged = command_utils._merge_environment({"Path": str(tmp_path)}, windows=True)
    assert merged["Path"] == str(tmp_path)
    assert "PATH" not in merged
    assert os.environ["PATH"] == "parent"


def test_explicit_executable_path_is_preserved(tmp_path: Path) -> None:
    executable = tmp_path / "tool.exe"
    assert command_utils._resolve_command([str(executable), "--version"], {"Path": ""}) == [
        str(executable),
        "--version",
    ]


def test_build_tool_checks_resolve_from_child_path(tmp_path: Path) -> None:
    env = {"Path": str(tmp_path)}
    with (
        patch.object(
            command_utils.shutil, "which", side_effect=lambda name, path: str(tmp_path / name)
        ) as which,
        patch.object(command_utils.subprocess, "run") as run,
    ):
        run.return_value = subprocess.CompletedProcess([], 0, "1.0\n", "")
        assert command_utils.check_build_tools(env)
    assert [call.args[0][0] for call in run.call_args_list] == [
        str(tmp_path / "cmake"),
        str(tmp_path / "ninja"),
    ]
    assert all(call.kwargs["path"] == str(tmp_path) for call in which.call_args_list)


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows and installed VS 2026")
def test_real_vs2026_compiles_cpp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Ensure the parent cannot resolve cl.exe; only vcvars' child PATH can.
    original_path = os.environ.get("PATH", "")
    parent_dirs = [
        directory
        for directory in original_path.split(os.pathsep)
        if not (Path(directory) / "cl.exe").is_file()
    ]
    monkeypatch.setenv("PATH", os.pathsep.join(parent_dirs))
    assert command_utils.shutil.which("cl.exe") is None
    env = utils.WindowsMsvcEnvironment().activate()
    source = tmp_path / "smoke.cpp"
    source.write_text("#include <iostream>\nint main() { std::cout << _MSC_VER; }\n")
    success, message = command_utils.run_command(
        ["cl.exe", "/nologo", "/EHsc", str(source), "/Fe:smoke.exe"],
        "Compile VS 2026 smoke test",
        cwd=tmp_path,
        env=env,
    )
    assert success, message
    result = subprocess.run(
        [str(tmp_path / "smoke.exe")], capture_output=True, text=True, check=True
    )
    assert int(result.stdout) >= 1950


@pytest.mark.skipif(os.name != "nt", reason="Requires cmd.exe")
def test_batch_path_with_shell_characters(tmp_path: Path) -> None:
    folder = tmp_path / "VS & %PATH% !tools"
    folder.mkdir()
    batch = folder / "vcvars64.bat"
    batch.write_text(
        "@echo off\nset VisualStudioVersion=18.0\nset VCToolsVersion=14.51\n", encoding="ascii"
    )
    with patch.object(utils, "find_vcvars", return_value=batch):
        env = {
            key.upper(): value for key, value in utils.WindowsMsvcEnvironment().activate().items()
        }
        assert env["VCTOOLSVERSION"] == "14.51"


def test_environment_cannot_redirect_vswhere(
    installation: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = tmp_path / "untrusted/Microsoft Visual Studio/Installer/vswhere.exe"
    fake.parent.mkdir(parents=True)
    fake.touch()
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "untrusted"))
    monkeypatch.setenv("PATH", str(fake.parent))
    result = subprocess.CompletedProcess([], 0, discovery(installation), "")
    with patch.object(utils.subprocess, "run", return_value=result) as run:
        assert utils.find_vcvars() == installation / "VC/Auxiliary/Build/vcvars64.bat"
    assert Path(run.call_args.args[0][0]) == (
        tmp_path / "installer-root/Microsoft Visual Studio/Installer/vswhere.exe"
    )


def test_folder_lookup_failure_does_not_launch_subprocess() -> None:
    with (
        patch.object(utils, "program_files_x86", side_effect=OSError("lookup failed")),
        patch.object(utils.subprocess, "run") as run,
        pytest.raises(OSError, match="lookup failed"),
    ):
        utils.find_vcvars()
    run.assert_not_called()


@pytest.mark.skipif(os.name != "nt", reason="Requires Windows Known Folder API and VS 2026")
def test_real_discovery_ignores_programfiles_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = utils.find_vcvars()
    assert expected is not None
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "untrusted"))
    assert utils.find_vcvars() == expected


@pytest.mark.parametrize(
    "status,folder", [(0, "valid"), (-2147467259, "valid"), (0, ""), (0, "relative")]
)
def test_known_folder_api_releases_memory_and_rejects_invalid_results(
    tmp_path: Path, status: int, folder: str
) -> None:
    import ctypes
    from unittest.mock import Mock
    from uuid import UUID

    text = str(tmp_path / "Program Files (x86) 日本語") if folder == "valid" else folder
    buffer = ctypes.create_unicode_buffer(text)
    shell32, ole32 = Mock(), Mock()

    def get_path(folder_id: object, flags: int, token: object, output: object) -> int:
        assert (
            ctypes.string_at(folder_id, 16) == UUID("7c5a40ef-a0fb-4bfc-874a-c0f2e0b9fa8e").bytes_le
        )
        assert flags == 0 and token is None
        ctypes.cast(output, ctypes.POINTER(ctypes.c_wchar_p))[0] = ctypes.cast(
            buffer, ctypes.c_wchar_p
        )
        return status

    shell32.SHGetKnownFolderPath.side_effect = get_path
    with patch.object(ctypes, "WinDLL", side_effect=[shell32, ole32], create=True) as load:
        if status == 0 and folder == "valid":
            assert utils.program_files_x86() == Path(text)
        else:
            with pytest.raises(OSError):
                utils.program_files_x86()
    assert [call.args[0] for call in load.call_args_list] == ["shell32.dll", "ole32.dll"]
    assert all(call.kwargs == {"winmode": 0x00000800} for call in load.call_args_list)
    ole32.CoTaskMemFree.assert_called_once()
    assert ctypes.cast(ole32.CoTaskMemFree.call_args.args[0], ctypes.c_void_p).value == (
        ctypes.addressof(buffer)
    )


@pytest.mark.parametrize("command", ["test_backend", "bench_backend"])
def test_backend_commands_use_mise_cmake(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
) -> None:
    from _lib import test as commands

    cmake = tmp_path / "mise" / ("cmake.exe" if os.name == "nt" else "cmake")
    ninja = tmp_path / "mise" / ("ninja.exe" if os.name == "nt" else "ninja")
    cmake.parent.mkdir(parents=True)
    cmake.touch()
    ninja.touch()

    class FakeEnvironment:
        def activate(self, out: object = None) -> dict[str, str]:
            return {"TEST_TOOLCHAIN": "injected", "PATH": "original"}

    (tmp_path / "build").mkdir()
    monkeypatch.setattr(commands.utils, "get_project_root", lambda: tmp_path)
    monkeypatch.setattr(
        commands, "_resolve_mise_build_tools", lambda *_args, **_kwargs: (cmake, ninja)
    )
    with patch.object(commands.utils, "run_command", return_value=(True, "")) as run:
        assert getattr(commands, command)(environment=FakeEnvironment())

    ctest = cmake.with_name("ctest.exe" if cmake.suffix.lower() == ".exe" else "ctest")
    assert all(Path(call.args[0][0]) == ctest for call in run.call_args_list)
    assert all(
        call.kwargs["env"] == {"TEST_TOOLCHAIN": "injected", "PATH": "original"}
        for call in run.call_args_list
    )


def test_activation_failure_prevents_test_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from _lib import test as commands

    class FailingEnvironment:
        def activate(self, out: object = None) -> dict[str, str]:
            raise RuntimeError("activation failed")

    (tmp_path / "build").mkdir()
    monkeypatch.setattr(commands.utils, "get_project_root", lambda: tmp_path)
    with patch.object(commands.utils, "run_command") as run, pytest.raises(RuntimeError):
        commands.test_backend(environment=FailingEnvironment())
    run.assert_not_called()
