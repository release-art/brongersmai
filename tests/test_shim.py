"""The gates for the C shim and the bridge's Blood code: the extensions' tests, run again on instrumented builds."""

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import blood_cov

from tests.conftest import ROOT, SAMPLES, Build, extension_file

COVERAGE = ("-fprofile-instr-generate", "-fcoverage-mapping")
SANITIZERS = ("-fsanitize=address,undefined", "-fno-sanitize-recover=undefined", "-fno-omit-frame-pointer")
TESTS = (
    "-m",
    "pytest",
    "tests/test_functions.py",
    "tests/test_objects.py",
    "tests/test_classes.py",
    "tests/test_guide.py",
    "tests/test_async.py",
    "-o",
    "addopts=",
    "--import-mode=importlib",
    "-p",
    "no:cacheprovider",
)

PYTHON = Path(sys.executable)


def _llvm(name: str, *arguments: str | Path) -> str:
    """Run one of LLVM's tools, of the same version as `clang`."""
    linux = Path(shutil.which("clang") or "").resolve().parent / name
    tool = [linux] if linux.exists() else ["xcrun", name]
    return subprocess.run([*tool, *arguments], capture_output=True, text=True, check=True).stdout


def _run_the_tests(extensions: Path, python: Path = PYTHON, *arguments: str, **environment: str) -> None:
    command = [str(python), *TESTS, f"--extensions={extensions}", *arguments]
    ran = subprocess.run(command, capture_output=True, text=True, check=False, env={**os.environ, **environment})
    assert ran.returncode == 0, ran.stdout + ran.stderr


@pytest.fixture(scope="session")
def instrumented(build_samples: Build) -> Path:
    """The sample extensions with coverage of the shim, and with symbols for the Blood code."""
    return build_samples("instrumented", *COVERAGE, compiler="clang", debug=True)


def test_every_line_and_branch_of_the_shim_runs(instrumented: Path, tmp_path: Path) -> None:
    _run_the_tests(instrumented, LLVM_PROFILE_FILE=str(tmp_path / "%p.profraw"))
    profile = tmp_path / "profile"
    _llvm("llvm-profdata", "merge", "-o", profile, *tmp_path.glob("*.profraw"))
    library, shim = extension_file(instrumented, "kitchen_sink"), instrumented / "temp/kitchen_sink-blood/shim.c"
    measured = (f"-instr-profile={profile}", library, shim)
    totals = json.loads(_llvm("llvm-cov", "export", "-summary-only", *measured))["data"][0]["totals"]
    lines = _llvm("llvm-cov", "show", "--show-branches=count", *measured)
    assert (totals["lines"]["percent"], totals["branches"]["percent"]) == (100, 100), lines


def test_the_sanitizers_find_nothing(build_samples: Build) -> None:
    extensions = build_samples("sanitized", *SANITIZERS, compiler="clang")
    # Python isn't built with the sanitizer, so its library must be loaded first.
    darwin = sys.platform == "darwin"
    library = "libclang_rt.asan_osx_dynamic.dylib" if darwin else f"libclang_rt.asan-{platform.machine()}.so"
    found = subprocess.run(["clang", f"-print-file-name={library}"], capture_output=True, text=True, check=True)
    environment = {"DYLD_INSERT_LIBRARIES" if darwin else "LD_PRELOAD": found.stdout.strip()}
    # On macOS, `python` can be a launcher that starts the real one without this setting.
    real = Path(sys.base_prefix, "Resources/Python.app/Contents/MacOS/Python")
    environment |= {"__PYVENV_LAUNCHER__": sys.executable} if real.exists() else {}
    options = {"ASAN_OPTIONS": "detect_leaks=0:quarantine_size_mb=8", "PYTHONMALLOC": "malloc"}
    # Two tests start a Python of their own, without the library.
    _run_the_tests(
        extensions,
        real if real.exists() else PYTHON,
        "-k",
        "not globally and not first_import",
        **environment,
        **options,
    )


def test_every_line_of_the_bridge_in_blood_runs(
    instrumented: Path, blood: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLVM_PROFILE_FILE", str(tmp_path / "%p.profraw"))
    workspace, library = instrumented / "temp/kitchen_sink-blood", extension_file(instrumented, "kitchen_sink")
    if sys.platform == "darwin":  # lldb sees only part of the symbols in a static library, unless they are gathered
        subprocess.run(["dsymutil", library], check=True)
    command = [sys.executable, *TESTS, f"--extensions={instrumented}"]
    called = blood_cov.measure(library, workspace, command)
    assert called.status == 0, called.output + called.errors

    # The derive runs inside the compiler, so a program calls it again.
    for name in ("py", "driver"):
        shutil.copytree(ROOT / "src/brongersmai/py" if name == "py" else SAMPLES / name, tmp_path / name)
    (tmp_path / "workspace.blood").write_text('Workspace {\n    members: ["py", "driver"]\n}\n')
    driver = tmp_path / "driver.out"
    build = [blood, "build", "driver.main", "--dev", "--symbols", "-o", driver]
    subprocess.run(build, cwd=tmp_path, check=True)
    derived = blood_cov.measure(driver, tmp_path, [str(driver)])
    assert derived.status == 0, derived.output + derived.errors
    assert derived.output == (SAMPLES / "driver/expected.txt").read_text()

    # And only the build's own program uses the type hints.
    printer = tmp_path / "stubs.out"
    subprocess.run([blood, "build", "glue.main", "--dev", "--symbols", "-o", printer], cwd=workspace, check=True)
    printed = blood_cov.measure(printer, workspace, [str(printer)])
    assert printed.status == 0, printed.output + printed.errors

    missed: dict[str, frozenset[int]] = {}
    for run, folder in ((called, workspace), (derived, tmp_path), (printed, workspace)):
        for path, file in run.files.items():
            if path.parent == (folder / "py").resolve():
                missed[path.name] = missed.get(path.name, file.missed) & file.missed
    without_code = {"package.blood", "python.blood"}
    assert set(missed) == {path.name for path in (tmp_path / "py").iterdir()} - without_code
    assert not any(missed.values()), {name: sorted(lines) for name, lines in missed.items()}
