"""Configure the benchmark build with a validated build type."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_TYPE_ARGS = {
    "Release": "-DCMAKE_BUILD_TYPE=Release",
    "Debug": "-DCMAKE_BUILD_TYPE=Debug",
}


def main() -> None:
    build_type = os.environ.get("BUILD_TYPE", "")
    if build_type not in BUILD_TYPE_ARGS:
        raise ValueError("BUILD_TYPE must be Release or Debug")
    subprocess.run(
        [
            "cmake",
            "-B",
            "build",
            "-G",
            "Ninja",
            BUILD_TYPE_ARGS[build_type],
            "-DBUILD_TESTS=ON",
            "-DCMAKE_CXX_COMPILER_LAUNCHER=ccache",
            "-DCMAKE_C_COMPILER_LAUNCHER=ccache",
        ],
        cwd=ROOT,
        check=True,
    )


if __name__ == "__main__":
    main()
