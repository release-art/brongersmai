"""Builds the Blood extensions that the tests import, from `tests/samples/bridge`."""

import fcntl
import importlib
import os
import sys
import textwrap
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from types import ModuleType

import pytest
from setuptools import Distribution, Extension

from brongersmai import BloodExtension, build_ext

ROOT = Path(__file__).parent.parent
GUIDE = "Wrapping", "Base", "Sub", "SubSub", "Prefilled", "Abstract", "Described", "Answer", "Returning"
SAMPLES = Path("tests/samples/bridge")
WARNINGS = ("-Wall", "-Wextra", "-Werror")
# So that `coverage` finds what an extension runs of `_async.py`.
ASYNC_FILE = '-DBRONGERSMAI_ASYNC_FILE="src/brongersmai/_async.py"'
ASYNC_THREADS = 4

Build = Callable[..., Path]


def pytest_addoption(parser: pytest.Parser) -> None:
    """Let the gates' own tests run the others on an extension built in a special way."""
    parser.addoption("--extensions", type=Path, help="test the extensions in this folder instead of building them")


@pytest.fixture(scope="session")
def blood() -> Iterator[Path]:
    """Put the pinned compiler first on PATH. Returns the compiler."""
    with pytest.MonkeyPatch.context() as patch:
        patch.chdir(ROOT)
        patch.setenv("PATH", f"{ROOT / '.blood/dist'}{os.pathsep}{os.environ['PATH']}")
        patch.setenv("XDG_CACHE_HOME", str(ROOT / ".blood/cache"))
        yield ROOT / ".blood/dist/blood"


def build(
    folder: Path,
    extensions: Sequence[Extension],
    *,
    debug: bool = False,
    inplace: bool = False,
    package: str | None = None,
) -> None:
    """Build extensions into a folder, as `setup.py build_ext` does."""
    command = build_ext(Distribution({"name": "samples", "ext_modules": list(extensions)}))
    command.build_lib = str(folder)
    command.build_temp = str(folder / "temp")
    command.debug = debug
    command.inplace = inplace
    command.package = package
    command.ensure_finalized()
    with (ROOT / ".blood/tests.lock").open("w") as lock:  # on macOS, builds that share a new cache can fail
        fcntl.flock(lock, fcntl.LOCK_EX)
        command.run()


def write_package(folder: Path, name: str, code: str) -> Path:
    """Write a Blood package with this code, which can use the bridge. Returns its folder."""
    package = folder / name
    package.mkdir(parents=True)
    settings = f"""\
        Package {{
            name: "{name}"
            src: "."
            caps: []
            deps: [Dep {{ name: "py", allow_ffi: true }}]
        }}
        """
    (package / "package.blood").write_text(textwrap.dedent(settings))
    (package / f"{name}.blood").write_text(code)
    return package


def build_small(
    folder: Path,
    code: str,
    *,
    submodules: Mapping[str, str] | None = None,
    classes: Mapping[str, str | None] | None = None,
) -> Path:
    """Build an extension called `small` from the service `small.Small`. Returns its file."""
    package = write_package(folder / "code", "small", "namespace small\n\n" + textwrap.dedent(code))
    build(folder, [BloodExtension("small", str(package), "small.Small", submodules=submodules, classes=classes)])
    return extension_file(folder, "small")


@pytest.fixture(scope="session")
def build_samples(blood: Path, tmp_path_factory: pytest.TempPathFactory) -> Build:
    """A function that builds the sample extensions, with extra flags for the C compiler and linker."""
    # Once for all of pytest-xdist's workers, whose own folders are next to each other.
    shared = tmp_path_factory.getbasetemp()
    if "PYTEST_XDIST_WORKER" in os.environ:
        shared = shared.parent

    def build_with(name: str, *flags: str, compiler: str | None = None, debug: bool = False) -> Path:
        folder, finished = shared / name, shared / f"{name}.finished"
        extensions = [
            BloodExtension(
                "kitchen_sink",
                str(SAMPLES / "kitchen"),
                "kitchen.Sink",
                submodules={
                    "misuse": "kitchen.Misuse",
                    "host": "kitchen.Host",
                    "objects": "kitchen.Objects",
                    "waiting": "kitchen.Waiting",
                },
                classes={
                    "kitchen.Counter": "kitchen.CounterMethods",
                    "kitchen.Number": "kitchen.NumberMethods",
                    "kitchen.Color": None,
                    "kitchen.Animal": "kitchen.AnimalMethods",
                    "kitchen.Dog": "kitchen.DogMethods",
                    "kitchen.Registry": "kitchen.RegistryMethods",
                    "kitchen.Numbers": "kitchen.NumbersMethods",
                    "kitchen.Countdown": "kitchen.CountdownMethods",
                    "kitchen.Holder": None,
                    "kitchen.Node": "kitchen.NodeMethods",
                    "kitchen.Traced": "kitchen.TracedMethods",
                    "kitchen.Callbacks": "kitchen.CallbacksMethods",
                    "kitchen.Session": "kitchen.SessionMethods",
                    "kitchen.Figure": "kitchen.FigureMethods",
                    **{f"kitchen.{name}": f"kitchen.{name}Methods" for name in GUIDE},
                    "kitchen.Shaped": None,
                    "kitchen.Tally": "kitchen.TallyMethods",
                },
                async_threads=ASYNC_THREADS,
            ),
            BloodExtension("nested.twin", str(SAMPLES / "kitchen"), "kitchen.Sink"),
            BloodExtension(
                "clash", str(SAMPLES / "kitchen"), "kitchen.Clash", classes={"kitchen.Number": "kitchen.ClashMethods"}
            ),
        ]
        for extension in extensions:
            extension.extra_compile_args = [*WARNINGS, ASYNC_FILE, *flags]
            extension.extra_link_args = list(flags)
        with (shared / f"{name}.lock").open("w") as lock, pytest.MonkeyPatch.context() as patch:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if not finished.exists():
                if compiler:
                    patch.setenv("CC", compiler)
                build(folder, extensions, debug=debug)
                finished.touch()
        return folder

    return build_with


@pytest.fixture(scope="session")
def extensions(request: pytest.FixtureRequest) -> Iterator[Path]:
    """The folder with the sample extensions, on the import path."""
    folder: Path | None = request.config.getoption("--extensions")
    if folder is None:
        build_samples: Build = request.getfixturevalue("build_samples")
        folder = build_samples("extensions")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "path", [str(folder), *sys.path])
        yield folder


@pytest.fixture(scope="session")
def sink(extensions: Path) -> ModuleType:
    """The sample extension with one of everything."""
    return importlib.import_module("kitchen_sink")


@pytest.fixture(scope="session")
def misuse(sink: ModuleType) -> ModuleType:
    """Its submodule that does what it shouldn't."""
    return sink.misuse


@pytest.fixture(scope="session")
def objects(sink: ModuleType) -> ModuleType:
    """Its submodule for containers and Python objects."""
    return sink.objects


def extension_file(folder: Path, name: str) -> Path:
    """Where a build puts the extension `name`."""
    return folder / f"{name}.abi3.so"
