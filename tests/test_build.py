"""How extensions are built, and what the builder says when they can't be."""

import importlib.util
import os
import textwrap
from pathlib import Path
from types import ModuleType

import pytest
from setuptools import Extension

from brongersmai import BloodExtension, BuildError, Error

from tests.conftest import build

PACKAGE = """\
    Package {
        name: "small"
        src: "."
        caps: []
        deps: [Dep { name: "py", allow_ffi: true }]
    }
    """


def _build(folder: Path, code: str) -> Path:
    """Build an extension called `small` from the service `small.Small`. Returns its file."""
    package = folder / "small"
    package.mkdir()
    (package / "package.blood").write_text(textwrap.dedent(PACKAGE))
    (package / "small.blood").write_text("namespace small\n\n" + textwrap.dedent(code))
    build(folder, [BloodExtension("small", str(package), "small.Small")])
    return folder / "small.abi3.so"


def _import(library: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(library.name.partition(".")[0], library)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_build_without_the_compiler_says_what_to_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", os.defpath)
    with pytest.raises(BuildError, match=r"^the Blood compiler is not on PATH: install Blood 0\.0\.26$") as caught:
        _build(tmp_path, "")
    assert isinstance(caught.value, Error)


@pytest.mark.usefixtures("blood")
@pytest.mark.parametrize(
    ("code", "message"),
    [
        (
            """\
            @derive(py.Module)
            pub service Small { fn grow(mut n: i64) }
            pub layer Small.Live: Small { fn grow(mut n: i64) { n += 1 } }
            """,
            "a Python function can't change its argument: remove `mut`",
        ),
        (
            """\
            @derive(py.Module)
            pub service Small { fn fork() -> i64 }
            pub layer Small.Live: Small needs { std.tasks.Tasks, py.Python } {
                fn fork() -> i64 {
                    scope {
                        let task = fork { py.Python.none().to_i64() }
                        std.tasks.Task.join_ok(move task)
                    }
                }
            }
            """,
            "worker_violation",
        ),
    ],
)
def test_code_that_cannot_work_is_refused_by_the_compiler(
    code: str, message: str, tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(BuildError, match=r"^the Blood code did not compile: the compiler's messages are above$"):
        _build(tmp_path, code)
    output = capfd.readouterr()
    assert message in output.out + output.err


@pytest.mark.usefixtures("blood")
def test_a_default_that_is_not_python_is_an_error_on_import(tmp_path: Path) -> None:
    library = _build(
        tmp_path,
        """\
        @derive(py.Module)
        pub service Small { fn same(@py.Module(default: "1 +") n: i64) -> i64 }
        pub layer Small.Live: Small { fn same(n: i64) -> i64 { n } }
        """,
    )
    with pytest.raises(SyntaxError):
        _import(library)


@pytest.mark.usefixtures("blood")
def test_an_error_with_an_unknown_base_is_an_error_on_import(tmp_path: Path) -> None:
    library = _build(
        tmp_path,
        """\
        @derive(Show)
        @py.Module(base: "NoSuchError")
        pub struct Bad {}
        @derive(py.Module)
        pub service Small { fn fail_now() fails { Bad } }
        pub layer Small.Live: Small { fn fail_now() fails { Bad } { fail Bad {} } }
        """,
    )
    with pytest.raises(AttributeError, match="NoSuchError"):
        _import(library)


@pytest.mark.usefixtures("blood")
def test_a_python_built_for_two_processors_builds_for_ours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CFLAGS", "-arch x86_64")
    monkeypatch.setenv("LDFLAGS", "-arch x86_64")
    library = _build(
        tmp_path,
        """\
        @derive(py.Module)
        pub service Small { fn one() -> i64 }
        pub layer Small.Live: Small { fn one() -> i64 { 1 } }
        """,
    )
    assert _import(library).one() == 1


def test_an_extension_in_c_is_built_as_usual(tmp_path: Path) -> None:
    source = tmp_path / "plain.c"
    code = """\
        #include <Python.h>
        static PyModuleDef plain = {PyModuleDef_HEAD_INIT, .m_name = "plain"};
        PyMODINIT_FUNC PyInit_plain(void) { return PyModuleDef_Init(&plain); }
        """
    source.write_text(textwrap.dedent(code))
    build(tmp_path, [Extension("plain", [str(source)])])
    assert _import(next(tmp_path.glob("plain.*.so"))).__name__ == "plain"
