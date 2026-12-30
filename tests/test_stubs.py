"""The type stubs that a build writes."""

import json
import subprocess
import sys
import textwrap
from pathlib import Path
from types import ModuleType

import pytest

from tests.conftest import build_small


def _check(extensions: Path, folder: Path, code: str) -> list[str]:
    """Check code that uses the extensions in a folder with pyright. Returns the lines with errors."""
    lines = textwrap.dedent(code).splitlines()
    (folder / "checked.py").write_text("\n".join(lines))
    settings = {
        "include": ["checked.py"],
        "extraPaths": [str(extensions)],
        "typeCheckingMode": "strict",
        "pythonVersion": "3.11",
    }
    (folder / "pyrightconfig.json").write_text(json.dumps(settings))
    command = [sys.executable, "-m", "pyright", "--outputjson", "--project", folder]
    ran = subprocess.run(command, capture_output=True, text=True, check=False)
    found = json.loads(ran.stdout)["generalDiagnostics"]
    return [lines[number] for number in sorted({one["range"]["start"]["line"] for one in found})]


def test_pyright_accepts_code_that_uses_the_stubs(extensions: Path, tmp_path: Path) -> None:
    code = """\
        from dataclasses import dataclass
        from typing import Any, assert_type

        import kitchen_sink as kitchen
        from kitchen_sink import objects

        counter = kitchen.Counter(1, name="a")
        assert_type(counter, kitchen.Counter)
        counter.count = 3
        counter.double = counter.count
        del counter.double
        assert_type(kitchen.Counter.LIMIT, int)
        assert_type(kitchen.Counter.sum([counter]), kitchen.Counter)
        assert_type(kitchen.Number(1) + kitchen.Number(2), kitchen.Number)
        assert_type(kitchen.Color.Red, kitchen.Color)
        assert_type(kitchen.Registry()["a"], Any)
        assert_type([left for left in kitchen.Countdown(3)], list[int])
        match kitchen.Figure.unit():
            case kitchen.Figure.Circle(radius):
                assert_type(radius, float)
            case kitchen.Figure.Rectangle(width, height):
                assert_type((width, height), tuple[float, float])
            case _:
                pass
        try:
            kitchen.check("a", 0)
        except kitchen.TooLong as error:
            assert_type(error.args, tuple[Any, ...])


        @dataclass
        class Dot:
            x: float


        assert_type(objects.echo_point(Dot(1.0))["class"], int)
        assert_type(objects.echo_settings({"name": "a", "sizes": (1, 2)})["sizes"], list[int])
        assert_type(kitchen.objects.echo_two((1, "a")), tuple[int, str])
        lists = {"a": [1]}
        objects.echo_dict(lists)
        objects.echo_shape("Empty")
        objects.echo_shape(Dot(1.0))
        objects.echo_shape((1, 2.0))
        objects.echo_tree((1, [2, (3, 4)]))
        objects.gather(1, 2, 3, extra=4, more=5)


        async def main() -> None:
            assert_type(await kitchen.waiting.nap(1, who="me"), str)
            assert_type([number async for number in kitchen.waiting.numbers(1)], list[int])
            assert_type(await kitchen.waiting.total(kitchen.waiting.numbers(1)), tuple[int, bool])
            assert_type([number async for number in counted], list[int])
            async with counted as same:
                assert_type(same, kitchen.Tally)


        counted = kitchen.Tally(1)
        """
    assert _check(extensions, tmp_path, code) == []


def test_pyright_finds_mistakes_with_the_stubs(extensions: Path, tmp_path: Path) -> None:
    code = """\
        import kitchen_sink as kitchen
        kitchen.Counter("a")
        kitchen.Counter(1).label = "a"
        kitchen.Counter(1).missing
        kitchen.Number(1) + "a"
        kitchen.echo_i64("a")
        kitchen.objects.echo_settings({"name": 1, "sizes": []})
        kitchen.objects.echo_shape(1.5)
        kitchen.waiting.total([1])
        """
    assert _check(extensions, tmp_path, code) == textwrap.dedent(code).splitlines()[1:]


@pytest.mark.usefixtures("blood")
def test_a_stub_is_valid_python_whatever_names_the_blood_code_has(tmp_path: Path) -> None:
    code = """\
        /// Ends with a "quote"
        @derive(py.Module)
        pub service Small {
            @py.Module(name: "import")
            fn never() -> i64
            fn list(v: Vec<Wrapped<i64>>) -> Wrapped<str>
            fn after(when: When, lists: Vec<Wrapped<f64>>) -> When
        }
        pub layer Small.Live: Small {
            fn never() -> i64 { 1 }
            fn list(v: Vec<Wrapped<i64>>) -> Wrapped<str> { Wrapped<str> { value: "", int: 1 } }
            fn after(when: When, lists: Vec<Wrapped<f64>>) -> When { when }
        }

        /// A submodule.
        @derive(py.Module)
        pub service More { fn boxes(v: Box_) -> Vec<Box_> }
        pub layer More.Live: More { fn boxes(v: Box_) -> Vec<Box_> { [v] } }

        @derive(py.FromPy, py.IntoPy)
        pub struct Wrapped<T> { value: T, int: i64 }

        /// A conversion by hand.
        @derive(Copy)
        pub struct When { day: i64 }
        impl py.FromPy for When {
            fn from_val(move v: py.Val) -> When fails { py.Mismatch } { When { day: py.FromPy.from_val<i64>(move v)? } }
            fn hint(mut known: py.Hints) -> str { "datetime.date" }
        }
        impl py.IntoPy for When { fn into_val(move v: When) -> py.Val { .Int(v.day) } }

        @derive(Copy, py.Class)
        @py.Class(name: "Box")
        pub struct Box_ {
            size: i64,
            /// How many are inside.
            @py.Class(get: true)
            pub count: i64,
        }

        @derive(py.Methods)
        pub service BoxMethods {
            fn __new__(cls: i64) -> Box_
            /// A regular expression, \\d.
            fn str(this: Box_, class: str) -> i64
            @py.Setter
            fn set_size(mut this: Box_, value: i64)
            /// Another one.
            fn Box(this: Box_) -> Box_
        }
        pub layer BoxMethods.Live: BoxMethods {
            fn __new__(cls: i64) -> Box_ { Box_ { size: cls, count: 0 } }
            fn str(this: Box_, class: str) -> i64 { this.size }
            fn set_size(mut this: Box_, value: i64) { this.size = value }
            fn Box(this: Box_) -> Box_ { this }
        }
        """
    build_small(tmp_path, code, submodules={"more": "small.More"}, classes={"small.Box_": "small.BoxMethods"})
    stub = '''\
        """Ends with a "quote"
        """

        import builtins
        import collections.abc
        import datetime
        import small
        import typing

        from . import more as more

        class _WrappedLike(typing.Protocol):
            @property
            def value(self) -> builtins.int: ...
            @property
            def int(self) -> builtins.int: ...

        _Wrapped = typing.TypedDict("_Wrapped", {'value': str, 'int': int})

        class _WrappedLike_(typing.Protocol):
            @property
            def value(self) -> float: ...
            @property
            def int(self) -> builtins.int: ...

        class BloodTrap(BaseException):
            """A crash in Blood code."""

        class Box:
            @property
            def count(self) -> int:
                """How many are inside."""
            @property
            def size(self) -> typing.Never: ...
            @size.setter
            def size(self, value: int) -> None: ...
            def __new__(cls, cls_: int) -> typing.Self: ...
            def str(self, class_: builtins.str) -> int:
                """A regular expression, \\\\d."""
            def Box(self) -> small.Box:
                """Another one."""

        def list(v: collections.abc.Sequence[_WrappedLike]) -> _Wrapped: ...

        def after(when: datetime.date, lists: collections.abc.Sequence[_WrappedLike_]) -> typing.Any: ...
        '''
    assert (tmp_path / "small/__init__.pyi").read_text() == textwrap.dedent(stub)
    more = '''\
        """A submodule."""

        import small

        def boxes(v: small.Box) -> list[small.Box]: ...
        '''
    assert (tmp_path / "small/more.pyi").read_text() == textwrap.dedent(more)
    assert _check(tmp_path, tmp_path, "import small\n\nprint(small.Box, small.more.boxes)\n") == []


def test_the_stubs_describe_every_name_that_the_module_has(extensions: Path, sink: ModuleType) -> None:
    stub = (extensions / "kitchen_sink/__init__.pyi").read_text()
    missing = [name for name in vars(sink) if not name.startswith("__") and f"def {name}(" not in stub]
    missing = [name for name in missing if f"class {name}" not in stub and f"import {name} as {name}" not in stub]
    assert missing == []
