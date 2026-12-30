"""What Python sees of a Blood extension's functions. `test_shim.py` runs all of this again under each C gate."""

import gc
import importlib
import importlib.util
import inspect
import os
import pickle
import resource
import subprocess
import sys
import textwrap
import threading
import time
import tracemalloc
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

INTEGERS = {
    "echo_i8": (-(2**7), 2**7 - 1),
    "echo_i16": (-(2**15), 2**15 - 1),
    "echo_i32": (-(2**31), 2**31 - 1),
    "echo_i64": (-(2**63), 2**63 - 1),
    "echo_u8": (0, 2**8 - 1),
    "echo_u16": (0, 2**16 - 1),
    "echo_u32": (0, 2**32 - 1),
    "echo_u64": (0, 2**64 - 1),
}


class Index:
    """An integer of another library's."""

    def __init__(self, value: Callable[[], int]) -> None:
        self.value = value

    def __index__(self) -> int:
        return self.value()


class Floating:
    """A real number of another library's."""

    def __init__(self, value: Callable[[], float]) -> None:
        self.value = value

    def __float__(self) -> float:
        return self.value()


# Modules


def test_a_module_and_its_submodules_have_their_names_and_docs(sink: ModuleType) -> None:
    assert (sink.__name__, sink.__doc__) == ("kitchen_sink", "Everything at once.")
    assert importlib.import_module("kitchen_sink.misuse") is sink.misuse
    assert (sink.misuse.__name__, sink.misuse.__doc__) == ("kitchen_sink.misuse", "Wrong on purpose.")
    assert sink.misuse.many.__module__ == "kitchen_sink.misuse"


def test_a_function_has_a_signature_a_doc_and_a_module(sink: ModuleType) -> None:
    assert str(inspect.signature(sink.describe)) == """(a, /, b, c="it's, (c)", *, d, e=None)"""
    assert sink.describe.__doc__ == "Describe the arguments.\n\nThe second paragraph."
    assert (sink.describe.__name__, sink.describe.__module__) == ("describe", "kitchen_sink")
    assert str(inspect.signature(sink.nothing)) == "()"


def test_a_function_can_be_pickled(sink: ModuleType) -> None:
    assert pickle.loads(pickle.dumps(sink.describe)) is sink.describe


def test_two_extensions_live_in_one_process(sink: ModuleType) -> None:
    twin = importlib.import_module("nested.twin")
    assert twin.__name__ == "nested.twin"
    assert twin.BloodTrap is not sink.BloodTrap
    for module in (sink, twin, sink):
        assert module.echo_i64(3) == 3
        with pytest.raises(module.BloodTrap):
            module.trap("x")


def test_two_extensions_stay_apart_when_python_loads_libraries_globally(extensions: Path) -> None:
    program = """
        import os, sys
        sys.setdlopenflags(os.RTLD_GLOBAL | os.RTLD_NOW)
        import kitchen_sink, nested.twin
        assert not hasattr(nested.twin, "misuse")
        for module in (nested.twin, kitchen_sink):
            try:
                module.trap("x")
            except module.BloodTrap:
                pass
        """
    path = {**os.environ, "PYTHONPATH": str(extensions)}
    subprocess.run([sys.executable, "-c", textwrap.dedent(program)], env=path, check=True)


# Arguments


def test_arguments_are_passed_by_position_and_by_keyword_and_have_defaults(sink: ModuleType) -> None:
    assert sink.describe(1, 2, d=True) == "1 2 it's, (c) true none"
    assert sink.describe(1, 2, "c", d=False, e=1.5) == "1 2 c false 1.5"
    assert sink.describe(1, e=None, d=True, c="c", b=2) == "1 2 c true none"


@pytest.mark.parametrize(
    ("arguments", "keywords", "message"),
    [
        ((1, 2, "c", True), {}, "describe() takes at most 3 positional arguments (4 given)"),
        ((), {"a": 1}, "describe() got an unexpected keyword argument 'a'"),
        ((1, 2), {"d": True, "zz": 1}, "describe() got an unexpected keyword argument 'zz'"),
        ((1, 2), {"b": 3, "d": True}, "describe() got multiple values for argument 'b'"),
        ((), {}, "describe() missing required argument 'a'"),
        ((1,), {}, "describe() missing required argument 'b'"),
        ((1, 2), {}, "describe() missing required argument 'd'"),
    ],
)
def test_wrong_arguments_are_explained(
    sink: ModuleType, arguments: tuple[object, ...], keywords: dict[str, object], message: str
) -> None:
    with pytest.raises(TypeError) as caught:
        sink.describe(*arguments, **keywords)
    assert str(caught.value) == message


def test_a_function_can_have_many_parameters(misuse: ModuleType) -> None:
    assert misuse.many(*range(17)) == sum(range(17))


# Conversions


@pytest.mark.parametrize("name", INTEGERS)
def test_integers_keep_their_value_up_to_their_limits(sink: ModuleType, name: str) -> None:
    echo, (low, high) = getattr(sink, name), INTEGERS[name]
    for value in (low, 0, 1, high):
        assert echo(value) == value
    assert echo(True) == 1
    assert echo(False) == 0
    assert echo(Index(lambda: 7)) == 7
    for value in (low - 1, high + 1, 2**70, -(2**70), 10**400):
        with pytest.raises(OverflowError) as caught:
            echo(value)
        assert str(caught.value) == f"argument 'v': out of range for {name.removeprefix('echo_')}"


def test_floats_accept_any_number(sink: ModuleType) -> None:
    assert sink.echo_f64(0.1) == 0.1
    assert sink.echo_f64(float("inf")) == float("inf")
    for value in (3, True, False, 2**63, 2**70, -(2**70)):
        assert sink.echo_f64(value) == float(value)
    assert sink.echo_f64(Floating(lambda: 2.5)) == 2.5
    assert sink.echo_f32(0.1) == pytest.approx(0.1, rel=1e-7)
    for value in (10**400, -(10**400)):
        with pytest.raises(OverflowError) as caught:
            sink.echo_f64(value)
        assert str(caught.value) == "argument 'v': out of range for f64"


def test_other_values_keep_their_value(sink: ModuleType) -> None:
    assert sink.nothing() is None
    assert sink.echo_bool(True) is True
    assert sink.echo_bool(False) is False
    for text in ("", "short", "a\0b", "héllo wörld, longer than the 23 bytes Blood keeps in place"):
        assert sink.echo_str(text) == text
        assert sink.echo_bytes(text.encode()) == text.encode()
    assert sink.echo_bytes(bytearray(b"\xff\0")) == b"\xff\0"
    assert sink.echo_option(None) is None
    assert sink.echo_option(3) == 3


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("echo_i64", "x", "expected int, got str"),
        ("echo_u64", 1.0, "expected int, got float"),
        ("echo_f64", None, "expected float, got NoneType"),
        ("echo_bool", 1, "expected bool, got int"),
        ("echo_str", b"x", "expected str, got bytes"),
        ("echo_str", object(), "expected str, got object"),
        ("echo_bytes", "x", "expected bytes, got str"),
        ("echo_option", "x", "expected int or None, got str"),
    ],
)
def test_a_value_of_the_wrong_type_is_a_type_error(sink: ModuleType, name: str, value: object, message: str) -> None:
    with pytest.raises(TypeError) as caught:
        getattr(sink, name)(value)
    assert str(caught.value) == f"argument 'v': {message}"


def test_an_optional_value_can_be_refused_for_its_range_or_its_value(sink: ModuleType) -> None:
    with pytest.raises(OverflowError, match="argument 'v': out of range for i64"):
        sink.echo_option(2**70)
    assert sink.echo_even(2) == 2
    with pytest.raises(ValueError, match=r"^argument 'v': 3 is odd$"):
        sink.echo_even(3)


# Errors


def test_a_blood_error_becomes_an_exception_class_of_its_own(sink: ModuleType) -> None:
    with pytest.raises(sink.TooLong) as caught:
        sink.check("abc", 2)
    assert str(caught.value) == "TooLong { len: 3, text: abc }"
    assert sink.TooLong.__bases__ == (ValueError,)
    assert (sink.TooLong.__module__, sink.TooLong.__doc__) == ("kitchen_sink", "A text is too long.")
    assert sink.Odd.__bases__ == (Exception,)
    assert sink.check("abc", 3) == 3


@pytest.mark.parametrize(
    ("which", "error", "message"),
    [
        (0, "TooLong", "TooLong { len: 1, text: x }"),
        (1, "Odd", "Odd.Plain"),
        (2, "Odd", "Odd.Pair { 0: 2, 1: two }"),
        (3, "Odd", "Odd.Named { why: because }"),
        (4, "Malformed", "Malformed { at: 4 }"),
    ],
)
def test_each_error_of_a_function_keeps_its_type(sink: ModuleType, which: int, error: str, message: str) -> None:
    with pytest.raises(getattr(sink, error)) as caught:
        sink.complain(which)
    assert str(caught.value) == message


def test_a_function_without_arguments_can_fail(sink: ModuleType) -> None:
    with pytest.raises(sink.Odd):
        sink.complain_now()


def test_a_python_exception_passes_through_blood(sink: ModuleType) -> None:
    error = KeyError("mine")

    def fail() -> int:
        raise error

    for echo, value in ((sink.echo_i64, Index(fail)), (sink.echo_f64, Floating(fail))):
        with pytest.raises(KeyError) as caught:
            echo(value)
        assert caught.value is error
    with pytest.raises(UnicodeEncodeError):
        sink.echo_str("\ud800")


# Traps


def test_a_trap_becomes_an_exception_that_except_exception_lets_through(sink: ModuleType) -> None:
    with pytest.raises(sink.BloodTrap, match=r"index 4 out of bounds for len 3") as caught:
        sink.trap("abc")
    assert "kitchen/sink.blood:" in str(caught.value)
    assert not isinstance(caught.value, Exception)
    assert sink.echo_i64(1) == 1


def test_a_trap_with_the_gil_released_takes_it_back(sink: ModuleType) -> None:
    with pytest.raises(sink.BloodTrap):
        sink.trap_detached("abc")
    assert sink.echo_i64(1) == 1


def test_a_trap_in_a_nested_call_only_ends_that_call(sink: ModuleType) -> None:
    def recover() -> int:
        with pytest.raises(sink.BloodTrap):
            sink.trap("abc")
        return sink.echo_i64(5)

    assert sink.echo_i64(Index(recover)) == 5
    with pytest.raises(sink.BloodTrap, match="len 6"):
        sink.echo_i64(Index(lambda: sink.trap("nested")))


# The GIL


def test_other_threads_run_while_the_gil_is_released(sink: ModuleType) -> None:
    stop = threading.Event()
    stopped: list[bool] = []
    deadline = time.monotonic() + 30

    def work() -> None:
        while not stop.is_set() and time.monotonic() < deadline:
            sink.spin(1_000_000)
        stopped.append(stop.is_set())

    thread = threading.Thread(target=work)
    interval = sys.getswitchinterval()
    # Python itself won't switch threads in this time, so `stop` can only be set while `spin` has released the GIL.
    sys.setswitchinterval(1000)
    try:
        thread.start()
        stop.set()
        thread.join()
    finally:
        sys.setswitchinterval(interval)
    assert stopped == [True]


def test_a_detached_function_can_fail(sink: ModuleType) -> None:
    assert sink.spin_or_fail(4) == 3
    with pytest.raises(sink.TooLong):
        sink.spin_or_fail(0)


def test_eight_threads_can_call_at_once(sink: ModuleType) -> None:
    wrong: list[object] = []

    def work(number: int) -> None:
        for i in range(2_000):
            if sink.echo_i64(number + i) != number + i or sink.spin(3) != 3:
                wrong.append(number)
            with pytest.raises(sink.TooLong):
                sink.check(str(number) * 30, 1)
            with pytest.raises(sink.BloodTrap):
                sink.trap_detached("x")

    threads = [threading.Thread(target=work, args=(number,)) for number in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not wrong


def test_a_layer_can_use_files_and_threads(sink: ModuleType, tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.write_text("text")
    assert sink.host.read(str(file)) == "text"
    with pytest.raises(sink.host.IoError, match="No such file"):
        sink.host.read(str(tmp_path / "missing"))
    assert sink.host.fork() > 0


# Mistakes in Blood code


def test_using_python_without_the_gil_is_an_exception(misuse: ModuleType) -> None:
    for function in (misuse.use_detached, misuse.stay_detached):
        with pytest.raises(RuntimeError, match=r"^Blood used Python while the GIL was released$"):
            function()


def test_an_object_cannot_be_used_after_its_call(misuse: ModuleType) -> None:
    for handle in (0, 1, 2**40, 2**64 - 1):
        with pytest.raises(ReferenceError, match=r"^Blood used a Python object after the call it belonged to$"):
            misuse.use_too_late(handle)
    with pytest.raises(ReferenceError):
        misuse.use_undefined()


def test_raw_operations_stay_inside_their_memory(misuse: ModuleType) -> None:
    assert misuse.copy_wrongly("text", 9) == b"\7" * 104
    with pytest.raises(SystemError):
        misuse.refuse_wrongly()
    with pytest.raises(IndexError):
        misuse.raise_undefined()


def test_a_failure_without_an_exception_is_still_an_exception(misuse: ModuleType) -> None:
    with pytest.raises(SystemError, match=r"^Blood returned neither a value nor an error$"):
        misuse.fail_silently()


def test_a_later_failure_replaces_an_earlier_one(misuse: ModuleType) -> None:
    with pytest.raises(ReferenceError):
        misuse.fail_twice()


def test_a_failure_that_blood_recovers_from_is_forgotten(misuse: ModuleType) -> None:
    assert misuse.recover() is True


def test_a_call_can_hold_many_objects_but_not_endlessly_many(misuse: ModuleType) -> None:
    assert misuse.hoard(100_000) is None
    with pytest.raises(MemoryError):
        misuse.hoard(2**24)


# Memory


def _attempt(function: Callable[..., object], *arguments: object) -> None:
    try:
        function(*arguments)
    except BaseException as error:  # the calls under test fail in every way there is
        assert not isinstance(error, KeyboardInterrupt)


def test_calls_keep_no_references_and_no_memory(sink: ModuleType) -> None:
    text, data, index = "text " * 2_000, b"data " * 2_000, Index(lambda: 7)
    calls: list[tuple[Callable[..., object], tuple[object, ...]]] = [
        (sink.echo_str, (text,)),
        (sink.echo_bytes, (data,)),
        (sink.echo_i64, (index,)),
        (sink.echo_i64, (text,)),
        (sink.check, (text, 1)),
        (sink.check, (text, index, index)),
        (sink.misuse.hoard, (40,)),
        (sink.misuse.use_too_late, (index,)),
        (sink.misuse.use_detached, ()),
    ]

    def run(times: int) -> None:
        for _ in range(times):
            for function, arguments in calls:
                _attempt(function, *arguments)

    run(100)
    before = [sys.getrefcount(value) for value in (text, data, index)]
    nones = sys.getrefcount(None)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    tracemalloc.start()
    run(100)
    gc.collect()
    traced, _ = tracemalloc.get_traced_memory()
    run(12_000)
    gc.collect()
    grown = tracemalloc.get_traced_memory()[0] - traced
    tracemalloc.stop()
    assert [sys.getrefcount(value) for value in (text, data, index)] == before
    assert abs(sys.getrefcount(None) - nones) < 1_000  # not exact, as everything uses it
    assert grown < 10_000
    unit = 1 if sys.platform == "darwin" else 1024
    assert (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak) * unit < 50_000_000


def test_traps_keep_no_python_references(sink: ModuleType) -> None:
    text = "text " * 10
    before = sys.getrefcount(text)
    for _ in range(1_000):
        _attempt(sink.trap, text)
        _attempt(sink.trap_detached, text)
    assert sys.getrefcount(text) == before


def _fails_without_memory(run: Callable[[], object], allocation: int) -> bool:
    """Run something with one allocation failing, counted from its start. Returns whether it raised MemoryError."""
    testcapi: Any = importlib.import_module("_testcapi")
    gc.disable()  # so that only this runs without memory, and not coverage, which would crash
    trace = sys.gettrace()
    sys.settrace(None)
    testcapi.set_nomemory(allocation, allocation + 1)
    try:
        run()
    except MemoryError:
        return True
    finally:
        testcapi.remove_mem_hooks()
        sys.settrace(trace)
        gc.enable()
    return False


def test_a_call_that_runs_out_of_memory_raises_memory_error(sink: ModuleType, misuse: ModuleType) -> None:
    numbers = range(17)
    calls: list[Callable[[], object]] = [
        lambda: sink.echo_str("text"),
        lambda: _attempt_but_memory(sink.echo_str, 5),
        lambda: _attempt_but_memory(sink.echo_i8, 500),
        lambda: _attempt_but_memory(sink.check, "text", 1),
        lambda: misuse.many(*numbers),
        lambda: misuse.hoard(20),
    ]
    for call in calls:
        assert sum(_fails_without_memory(call, allocation) for allocation in range(40)) > 0


def _attempt_but_memory(function: Callable[..., object], *arguments: object) -> None:
    try:
        function(*arguments)
    except MemoryError:
        raise
    except Exception:
        return


def _fresh(extensions: Path, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, extensions / f"{name}.abi3.so")
    assert spec is not None
    return importlib.util.module_from_spec(spec)


def test_an_import_that_runs_out_of_memory_raises_memory_error(
    extensions: Path, sink: ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Python code can crash Python itself when memory runs out, so read the defaults without any.
    defaults = {"'it\\'s, (c)'": "it's, (c)", "None": None}
    monkeypatch.setattr("ast.literal_eval", defaults.__getitem__)
    execute: Callable[[ModuleType], object] = importlib.import_module("_imp").exec_dynamic
    attempts = 3_000
    failures = 0
    for allocation in range(attempts):
        module = _fresh(extensions, "kitchen_sink")
        failures += _fails_without_memory(partial(execute, module), allocation)
    assert 200 < failures < attempts
    assert sink.echo_i64(1) == 1


def test_a_module_without_a_name_cannot_be_filled(extensions: Path) -> None:
    module = _fresh(extensions, "kitchen_sink")
    del module.__name__
    with pytest.raises((AttributeError, SystemError)):  # Python 3.11 refuses it before we do
        importlib.import_module("_imp").exec_dynamic(module)
