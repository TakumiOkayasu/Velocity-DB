"""MSVC upgrades must invalidate PCH and object files before compilation."""

import io
import json
import os
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from _lib import build
from _lib.environment import BuildEnvironment
from _lib.windows_environment import WindowsMsvcEnvironment


class MsvcBuildTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.build_dir = self.root / "build"
        self.compiler = self.root / "toolset" / "cl.exe"
        self.compiler.parent.mkdir()
        for name in ("cl.exe", "c1xx.dll", "c2.dll"):
            self.compiler.with_name(name).write_bytes(b"old compiler")
        self.env = {"PATH": str(self.compiler.parent), "VSLANG": "1041"}
        self.which = patch.object(build.shutil, "which", return_value=str(self.compiler))
        self.which.start()
        self.addCleanup(self.which.stop)
        self.pch = self.build_dir / "backend/CMakeFiles/VelocityDBCore.dir/cmake_pch.cxx.pch"
        self.pch.parent.mkdir(parents=True)
        self.pch.write_bytes(b"old PCH")
        self.obj = self.pch.with_name("ssh_tunnel.cpp.obj")
        self.obj.write_bytes(b"old object")
        self.stamp = self.build_dir / "msvc-fingerprint.json"
        self.fingerprint = build._msvc_fingerprint(self.env)
        self.stamp.write_text(self.fingerprint, encoding="utf-8")
        self.source = self.root / "frontend/dist/index.html"
        self.source.parent.mkdir(parents=True)
        self.source.write_text("frontend")

    def prepare(self) -> None:
        build._prepare_msvc_build(
            self.root, self.build_dir, build._msvc_fingerprint(self.env), io.StringIO()
        )

    def test_unchanged_compiler_keeps_incremental_outputs(self) -> None:
        self.prepare()
        self.assertTrue(self.pch.exists())
        self.assertTrue(self.obj.exists())

    def test_in_place_updates_remove_nested_pch_and_objects(self) -> None:
        for name in ("cl.exe", "c1xx.dll", "c2.dll"):
            with self.subTest(binary=name):
                binary = self.compiler.with_name(name)
                metadata = binary.stat()
                binary.write_bytes(b"new compiler")
                os.utime(binary, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
                self.prepare()
                self.assertFalse(self.build_dir.exists())
                self.assertTrue(self.source.exists())
                binary.write_bytes(b"old compiler")
                self.pch.parent.mkdir(parents=True)
                self.pch.write_bytes(b"old PCH")
                self.obj.write_bytes(b"old object")
                self.stamp.write_text(self.fingerprint, encoding="utf-8")

    def test_compiler_path_change_invalidates_outputs(self) -> None:
        moved = self.root / "new-toolset"
        moved.mkdir()
        for name in ("cl.exe", "c1xx.dll", "c2.dll"):
            (moved / name).write_bytes(b"old compiler")
        with patch.object(build.shutil, "which", return_value=str(moved / "cl.exe")):
            self.prepare()
        self.assertFalse(self.pch.exists())

    def test_language_change_discards_cached_prefix_and_objects(self) -> None:
        # Contract: a prefix detected in the previous language cannot be reused by Ninja.
        # Expected: the language change regenerates the build tree with unchanged compilers.
        # Verification: real cached compiler metadata and objects disappear; source remains.
        old_language = self.env | {"VSLANG": "1033"}
        self.stamp.write_text(build._msvc_fingerprint(old_language), encoding="utf-8")
        compiler_info = self.build_dir / "CMakeFiles/4.4.3/CMakeCXXCompiler.cmake"
        compiler_info.parent.mkdir(parents=True)
        compiler_info.write_text(
            'set(CMAKE_CXX_CL_SHOWINCLUDES_PREFIX "Note: including file: ")\n',
            encoding="utf-8",
        )

        self.prepare()

        self.assertFalse(self.build_dir.exists())
        self.assertTrue(self.source.is_file())

    def test_removing_the_forced_language_discards_previous_outputs(self) -> None:
        self.stamp.write_text(
            build._msvc_fingerprint(self.env | {"VSLANG": "1033"}), encoding="utf-8"
        )
        self.env.pop("VSLANG")

        self.prepare()

        self.assertFalse(self.build_dir.exists())
        self.assertTrue(self.source.is_file())

    def test_language_key_casing_keeps_incremental_outputs(self) -> None:
        self.env["vSlAnG"] = self.env.pop("VSLANG")

        self.prepare()

        self.assertTrue(self.pch.is_file())
        self.assertTrue(self.obj.is_file())

    def test_legacy_and_corrupt_identity_rebuild(self) -> None:
        # The previous stamp schema recorded only compiler binaries, not their language.
        legacy = json.loads(self.fingerprint)
        legacy.pop("VSLANG", None)
        for identity in (None, "incomplete JSON", json.dumps(legacy, sort_keys=True)):
            with self.subTest(identity=identity):
                if identity is None:
                    self.stamp.unlink()
                else:
                    self.build_dir.mkdir()
                    self.stamp.write_text(identity)
                self.prepare()
                self.assertFalse(self.build_dir.exists())

    def test_missing_compiler_fails_before_cleanup(self) -> None:
        with (
            patch.object(build.shutil, "which", return_value=None),
            self.assertRaises(RuntimeError),
        ):
            self.prepare()
        self.assertTrue(self.pch.exists())

    def test_cached_compiler_change_removes_all_outputs(self) -> None:
        (self.build_dir / "CMakeCache.txt").write_text("CMAKE_CXX_COMPILER:FILEPATH=/old/cl.exe\n")
        build._clear_stale_cmake_cache(self.root, self.build_dir, self.env, out=io.StringIO())
        self.assertFalse(self.pch.exists())
        self.assertFalse(self.obj.exists())
        self.assertTrue(self.source.exists())

    def test_obsolete_compiler_works_cache_keeps_generated_outputs(self) -> None:
        """A cached WORKS result must not discard an unchanged toolchain's outputs.

        Expected: legacy WORKS results do not delete unchanged build outputs.
        Actual: cache cleanup is exercised with a legacy FALSE entry and real files.
        """
        cache = self.build_dir / "CMakeCache.txt"
        cache.write_text("CMAKE_CXX_COMPILER_WORKS:INTERNAL=FALSE\n", encoding="utf-8")
        build._clear_stale_cmake_cache(self.root, self.build_dir, self.env, out=io.StringIO())
        self.assertTrue(cache.is_file())
        self.assertTrue(self.pch.is_file())
        self.assertTrue(self.obj.is_file())

    @unittest.skipUnless(os.name == "nt", "Requires a Windows MSVC installation")
    def test_installed_msvc_identity_is_readable(self) -> None:
        self.which.stop()
        env = WindowsMsvcEnvironment().activate(out=io.StringIO())
        self.assertIn("c1xx.dll", build._msvc_fingerprint(env))

    def test_missing_compiler_dll_fails_before_cleanup(self) -> None:
        self.compiler.with_name("c1xx.dll").unlink()
        with self.assertRaises(OSError):
            self.prepare()
        self.assertTrue(self.pch.exists())

    def test_refuses_cleanup_outside_project(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "outside workspace"):
            build._prepare_msvc_build(self.root / "other-project", self.build_dir, "new")
        self.assertTrue(self.pch.exists())

    def test_backend_isolates_compiler_temp_and_records_identity_after_configure(self) -> None:
        # Both CMake phases use the same writable scratch directory. Even a failed
        # configure or compile must release it without changing the caller's Temp.
        inherited_temp = {"Temp": str(self.root / "missing user temp"), "tMp": "unused"}
        temp_dirs: list[Path] = []
        console_active = False

        @contextmanager
        def console_scope(out: io.StringIO | None = None) -> Iterator[None]:
            nonlocal console_active
            self.assertFalse(console_active)
            console_active = True
            try:
                yield
            finally:
                console_active = False

        def ensure_vcpkg(*args: object, **kwargs: object) -> Path:
            self.assertFalse(console_active)
            return self.root / "vcpkg"

        for configure_ok, compile_ok in ((False, False), (True, False), (True, True)):
            with self.subTest(configure_ok=configure_ok, compile_ok=compile_ok):
                self.compiler.write_bytes(b"new compiler")
                self.build_dir.mkdir(exist_ok=True)
                self.stamp.write_text(self.fingerprint, encoding="utf-8")
                calls = []
                environment = Mock(spec=BuildEnvironment)
                environment.activate.return_value = self.env | inherited_temp

                def run(
                    cmd: list[str],
                    _description: str,
                    *,
                    calls: list[str] = calls,
                    configure_ok: bool = configure_ok,
                    compile_ok: bool = compile_ok,
                    **kwargs: object,
                ) -> tuple[bool, str]:
                    self.assertTrue(console_active)
                    self.assertEqual(kwargs["cwd"], self.root)
                    env = kwargs["env"]
                    assert isinstance(env, dict)
                    self.assertEqual(env["VSLANG"], "1041")
                    temp_dir = Path(env["TMP"])
                    self.assertEqual(env["TEMP"], str(temp_dir))
                    self.assertEqual(
                        {key for key in env if key.upper() in {"TEMP", "TMP"}}, {"TEMP", "TMP"}
                    )
                    self.assertEqual(temp_dir.parent, self.build_dir)
                    if "--build" not in cmd:
                        self.assertFalse(self.pch.exists())
                        self.assertNotIn(temp_dir, temp_dirs)
                        temp_dirs.append(temp_dir)
                        (temp_dir / "compiler-intermediate").write_text("created by configure")
                        calls.append("configure")
                        self.assertFalse(self.stamp.exists())
                        return configure_ok, ""
                    calls.append("build")
                    self.assertEqual(temp_dir, temp_dirs[-1])
                    self.assertTrue((temp_dir / "compiler-intermediate").is_file())
                    self.assertEqual(
                        self.stamp.read_text(encoding="utf-8"), build._msvc_fingerprint(self.env)
                    )
                    return compile_ok, ""

                with (
                    patch.object(build.utils, "get_project_root", return_value=self.root),
                    patch.object(build.utils, "check_build_tools", return_value=True),
                    patch.object(build, "_ensure_vcpkg", side_effect=ensure_vcpkg),
                    patch.object(build, "msvc_console_encoding", side_effect=console_scope),
                    patch.object(
                        build,
                        "_resolve_mise_build_tools",
                        return_value=(self.root / "cmake.exe", self.root / "ninja.exe"),
                    ),
                    patch.object(build.utils, "run_command", side_effect=run),
                    patch.object(build.utils, "clear_webview2_cache"),
                ):
                    self.assertEqual(
                        build.build_backend(
                            environment=environment, copy_frontend=False, out=io.StringIO()
                        ),
                        configure_ok and compile_ok,
                    )
                environment.activate.assert_called_once()
                self.assertFalse(console_active)
                self.assertEqual(calls, ["configure", "build"] if configure_ok else ["configure"])
                self.assertEqual(self.stamp.exists(), configure_ok)
                self.assertFalse(temp_dirs[-1].exists())
                self.assertFalse((self.root / "missing user temp").exists())


if __name__ == "__main__":
    unittest.main()
