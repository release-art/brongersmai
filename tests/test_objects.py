"""Containers, structs, enums and Python objects in a Blood extension. `test_shim.py` runs all of this again."""

import collections
import os
import resource
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from types import ModuleType, SimpleNamespace

import pytest

from tests.memory import attempt, attempt_but_memory, check_that_nothing_is_kept, fails_without_memory


class Numbers:
    """A sequence of another library's."""

    def __len__(self) -> int:
        return 3

    def __getitem__(self, index: int) -> int:
        if index >= 3:
            raise IndexError
        return index


class Broken:
    """An object whose every use fails."""

    def __init__(self, error: BaseException) -> None:
        self.error = error

    def __getattr__(self, name: str) -> object:
        raise self.error

    def __iter__(self) -> Iterator[object]:
        raise self.error

    def __getitem__(self, index: int) -> object:
        raise self.error


def _arguments(*args: object, **named: object) -> tuple[object, object]:
    return args, named


# Containers


def test_containers_keep_their_values(objects: ModuleType) -> None:
    for name, value in (
        ("echo_list", [1, 2, 3]),
        ("echo_list", []),
        ("echo_lists", [["a", "b"], [], ["héllo wörld, longer than the 23 bytes Blood keeps in place"]]),
        ("echo_set", {1, 2, 3}),
        ("echo_set", set[int]()),
        ("echo_dict", {"b": [1], "a": []}),
        ("echo_small", {1: 2}),
        ("echo_one", (1,)),
        ("echo_two", (1, "two")),
        ("echo_three", (1, 2, 3)),
        ("echo_four", (1, 2, 3, 4)),
        ("echo_five", (1, 2, 3, 4, 5)),
        ("echo_six", (1, 2, 3, 4, 5, 6)),
        ("echo_maybe_list", [1]),
        ("echo_maybe_list", None),
        ("echo_evens", [2, 4]),
    ):
        result = getattr(objects, name)(value)
        assert (result, type(result)) == (value, type(value))
    assert list(objects.echo_dict({"b": [1], "a": []})) == ["b", "a"]
    for function in (objects.set_of_lists, objects.dict_of_lists):
        with pytest.raises(TypeError, match="unhashable"):
            function()


def test_a_list_can_be_given_as_any_sequence(objects: ModuleType) -> None:
    for value in ((0, 1, 2), range(3), Numbers(), collections.deque([0, 1, 2])):
        assert objects.echo_list(value) == [0, 1, 2]
    for kind in (frozenset[int], type("Set", (set,), {}), type("Frozen", (frozenset,), {})):
        assert objects.echo_set(kind({1})) == {1}
    assert objects.echo_dict(collections.OrderedDict(a=(1,))) == {"a": [1]}


@pytest.mark.parametrize(
    ("name", "value", "error", "message"),
    [
        ("echo_list", 1, TypeError, "expected a sequence, got int"),
        ("echo_list", "text", TypeError, "expected a sequence, got str"),
        ("echo_list", None, TypeError, "expected a sequence, got NoneType"),
        ("echo_list", [1, "x"], TypeError, "item 1: expected int"),
        ("echo_list", [2**70], OverflowError, "item 0: out of range for i64"),
        ("echo_evens", [2, 3], ValueError, "item 1: 3 is odd"),
        ("echo_lists", [[], ["a", 2]], TypeError, "item 1, item 1: expected str"),
        ("echo_set", [1], TypeError, "expected set, got list"),
        ("echo_set", {"x"}, TypeError, "an item: expected int"),
        ("echo_dict", [], TypeError, "expected dict, got list"),
        ("echo_dict", {1: []}, TypeError, "a key: expected str"),
        ("echo_dict", {"a": 1}, TypeError, "a value: expected a sequence"),
        ("echo_dict", {"a": ["x"]}, TypeError, "a value, item 0: expected int"),
        ("echo_two", [1, "two"], TypeError, "expected tuple, got list"),
        ("echo_two", (1, 2), TypeError, "item 1: expected str"),
        ("echo_two", (1,), ValueError, "expected a tuple of 2, got one of 1"),
        ("echo_maybe_list", 1, TypeError, "expected a sequence or None, got int"),
        ("echo_maybe_list", ["x"], TypeError, "item 0: expected int"),
    ],
)
def test_a_wrong_part_of_a_container_is_named(
    objects: ModuleType, name: str, value: object, error: type[Exception], message: str
) -> None:
    with pytest.raises(error) as caught:
        getattr(objects, name)(value)
    assert str(caught.value) == f"argument 'v': {message}"


def test_a_refinement_type_is_converted_as_the_type_it_refines(objects: ModuleType) -> None:
    assert [objects.echo_month(), objects.echo_month(12), objects.echo_summer(7), objects.echo_tag("a")] == [
        1,
        12,
        7,
        "a",
    ]
    assert objects.echo_months([1, 12]) == [1, 12]
    assert objects.echo_holiday({"name": "swim", "month": 7}) == {"name": "swim", "month": 7}
    assert [objects.echo_date(value) for value in (2, (2, 31), "x")] == [2, (2, 31), "x"]


@pytest.mark.parametrize(
    ("name", "value", "error", "message"),
    [
        ("echo_month", 13, ValueError, "expected Month (self >= 1 && self <= 12)"),
        ("echo_month", 256, OverflowError, "out of range for u8"),
        ("echo_month", "x", TypeError, "expected int, got str"),
        ("echo_summer", 13, ValueError, "expected Month (self >= 1 && self <= 12)"),
        ("echo_summer", 5, ValueError, "expected Summer (self >= 6 && self <= 8)"),
        ("echo_months", [1, 13], ValueError, "item 1: not a month"),
        ("echo_tag", "", ValueError, 'expected Tag (self != "")'),
        ("echo_holiday", {"name": "", "month": 7}, ValueError, "key 'name': expected Tag (self != \"\")"),
        (
            "echo_holiday",
            {"name": "x", "month": 9},
            ValueError,
            "key 'month': expected Summer (self >= 6 && self <= 8)",
        ),
    ],
)
def test_a_value_that_breaks_the_rule_of_its_type_is_refused(
    objects: ModuleType, name: str, value: object, error: type[Exception], message: str
) -> None:
    with pytest.raises(error) as caught:
        getattr(objects, name)(value)
    assert str(caught.value) == f"argument 'v': {message}"


def test_a_variant_whose_rule_a_value_breaks_does_not_fit(objects: ModuleType) -> None:
    for value in (13, (13, 1), ""):
        with pytest.raises((TypeError, ValueError)) as caught:
            objects.echo_date(value)
        assert "Date" in str(caught.value)


def test_an_exception_while_reading_a_container_passes_through(objects: ModuleType) -> None:
    error = KeyError("mine")
    for function in (objects.echo_list, objects.echo_point):
        with pytest.raises(KeyError) as caught:
            function(Broken(error))
        assert caught.value is error
    with pytest.raises(UnicodeEncodeError):
        objects.echo_lists([["\ud800"]])
    with pytest.raises(UnicodeEncodeError):
        objects.echo_dict({"\ud800": []})


def test_data_that_contains_itself_is_refused(objects: ModuleType) -> None:
    group = SimpleNamespace(label=None)
    group.members = [group]
    many: list[object] = []
    many.append(many)
    for function, value in ((objects.echo_shape, group), (objects.echo_tree, many)):
        with pytest.raises(ValueError, match=r"^nested too deeply$"):
            function(value)


# Structs and enums


def test_a_struct_reads_attributes_and_becomes_a_dict(objects: ModuleType) -> None:
    point = SimpleNamespace(x=1.5, **{"class": 2})
    assert objects.echo_point(point) == {"x": 1.5, "class": 2}
    with pytest.raises(AttributeError, match="x"):
        objects.echo_point(object())
    point.x = "text"
    with pytest.raises(TypeError, match=r"^argument 'v': attribute 'x': expected float$"):
        objects.echo_point(point)


def test_a_struct_can_have_type_parameters(objects: ModuleType) -> None:
    assert objects.echo_wrapped(SimpleNamespace(value=(1, 2))) == {"value": [1, 2]}


def test_a_struct_can_read_a_dict(objects: ModuleType) -> None:
    settings = {"name": "a", "sizes": [1, 2]}
    assert objects.echo_settings({**settings, "more": 1}) == settings
    with pytest.raises(KeyError, match="sizes"):
        objects.echo_settings({"name": "a"})
    with pytest.raises(TypeError, match=r"^argument 'v': key 'sizes', item 0: expected int$"):
        objects.echo_settings({"name": "a", "sizes": ["x"]})


def test_an_enum_takes_the_first_variant_that_fits(objects: ModuleType) -> None:
    dot = SimpleNamespace(x=1.0, **{"class": 2})
    group = SimpleNamespace(members=[(1, 2.0), "Empty", dot, SimpleNamespace(members=[], label=None)], label="four")
    cases: tuple[tuple[object, object], ...] = (
        ("Empty", "Empty"),
        ("other", "other"),
        ((1, 2), (1, 2.0)),
        (dot, {"x": 1.0, "class": 2}),
        (
            group,
            {
                "members": [(1, 2.0), "Empty", {"x": 1.0, "class": 2}, {"members": list[object](), "label": None}],
                "label": "four",
            },
        ),
    )
    for value, result in cases:
        assert objects.echo_shape(value) == result
    for wrong in (1, (1,), (1, "x"), SimpleNamespace(members=[1], label=None), Broken(KeyError("mine"))):
        with pytest.raises(TypeError, match=r"^argument 'v': expected Shape, got \w+$"):
            objects.echo_shape(wrong)


def test_an_enum_can_contain_itself(objects: ModuleType) -> None:
    tree: object = (1, [1, 2])
    for _ in range(60):  # trying each variant at each level would take forever
        tree = (tree, 2)
    assert objects.echo_tree(tree) == tree
    value = object()
    kept = SimpleNamespace(tag="t", value=value)
    assert objects.echo_tree((kept, [kept])) == ({"tag": "t", "value": value}, [{"tag": "t", "value": value}])
    with pytest.raises(TypeError, match=r"^argument 'v': expected Tree, got tuple$"):
        objects.echo_tree((1, ("x", 2)))
    assert objects.echo_tagged_shape((value, "text")) == (value, "text")
    assert objects.echo_expression(5) == 5
    with pytest.raises(ValueError, match=r"^argument 'v': nested too deeply$"):
        objects.echo_expression("x")


def test_an_exception_that_ends_a_program_is_not_a_variant_that_does_not_fit(objects: ModuleType) -> None:
    for error in (KeyboardInterrupt(), MemoryError()):
        with pytest.raises(type(error)) as caught:
            objects.echo_shape(Broken(error))
        assert caught.value is error


def test_an_optional_struct_or_enum_can_be_none(objects: ModuleType) -> None:
    point = SimpleNamespace(x=1.5, **{"class": 2})
    assert objects.echo_maybe_point(None) is None
    assert objects.echo_maybe_point(point) == {"x": 1.5, "class": 2}
    assert objects.echo_maybe_shape(None) is None
    assert objects.echo_maybe_shape(point) == {"x": 1.5, "class": 2}
    with pytest.raises(TypeError, match=r"^argument 'v': expected Shape or None, got int$"):
        objects.echo_maybe_shape(1)


# Objects


def test_an_object_stays_the_same_object(objects: ModuleType) -> None:
    value = object()
    assert objects.echo_object(value) is value
    assert objects.echo_object(None) is None
    assert objects.echo_maybe(value) is value
    assert objects.echo_maybe(None) is None
    assert objects.echo_objects([value, 1, value]) == [value, 1, value]
    assert objects.echo_object_dict({"a": value}) == {"a": value}
    assert objects.echo_tagged(SimpleNamespace(tag="t", value=value)) == {"tag": "t", "value": value}


def test_blood_uses_attributes_items_and_calls(objects: ModuleType) -> None:
    thing = SimpleNamespace(a=1)
    assert objects.attribute(thing, "a") == 1
    objects.set_attribute(thing, "b", [2])
    assert thing.b == [2]
    numbers = {"a": 1}
    assert objects.at(numbers, "a") == 1
    objects.set_at(numbers, "b", 2)
    assert numbers == {"a": 1, "b": 2}
    assert objects.call(lambda: 3) == 3
    assert objects.call_with(_arguments, {"k": thing}) == ((1, "two"), {"k": thing})
    assert objects.method("a,b", "split", ",") == ["a", "b"]
    assert objects.about([1, "x"]) == ("[1, 'x']", "[1, 'x']", 2)
    assert objects.is_none(None) is True
    assert objects.is_none(0) is False
    assert objects.is_a(True, "int") is True
    assert objects.is_a("x", "int") is False


def test_blood_iterates_imports_and_evaluates(objects: ModuleType) -> None:
    assert objects.total(n for n in range(5)) == 10
    assert objects.joined(["a", "b"]) == f"a{os.sep}b"
    assert objects.evaluate("a * 2 + len('xyz')", {"a": 4}) == 11


def test_an_exception_in_python_passes_through_blood(objects: ModuleType) -> None:
    error = KeyError("mine")
    broken = Broken(error)

    def fail() -> object:
        raise error

    def yields() -> Iterator[int]:
        yield 1
        raise error

    for call in (
        lambda: objects.call(fail),
        lambda: objects.attribute(broken, "a"),
        lambda: objects.at(broken, 0),
        lambda: objects.total(broken),
        lambda: objects.total(yields()),
    ):
        with pytest.raises(KeyError) as caught:
            call()
        assert caught.value is error
    with pytest.raises(AttributeError):
        objects.set_attribute(object(), "a", 1)
    with pytest.raises(TypeError):
        objects.set_at((), 0, 1)
    with pytest.raises(TypeError, match=r"^expected int, got str$"):
        objects.total(["x"])
    with pytest.raises(SyntaxError):
        objects.evaluate("1 +", {})


def test_blood_catches_and_raises_python_exceptions(objects: ModuleType) -> None:
    assert objects.number_or(3, 7) == 3
    assert objects.number_or("x", 7) == 7
    assert objects.why(lambda: 1) is None
    assert objects.why(lambda: 1 / 0) == "ZeroDivisionError('division by zero')"
    with pytest.raises(LookupError, match=r"^gone$"):
        objects.raise_built_in("LookupError", "gone")
    with pytest.raises(AttributeError):
        objects.raise_built_in("NoSuchError", "gone")
    error = ValueError("mine")
    with pytest.raises(ValueError, match="mine") as caught:
        objects.raise_object(error)
    assert caught.value is error
    with pytest.raises(TypeError, match=r"^Blood raised an object that isn't an exception$"):
        objects.raise_object(1)


def test_a_caught_exception_keeps_its_traceback(objects: ModuleType) -> None:
    seen: list[BaseException] = []

    class SeenError(Exception):
        def __repr__(self) -> str:
            seen.append(self)
            return "seen"

    def fail() -> None:
        raise SeenError

    assert objects.why(fail) == "seen"
    trace = seen[0].__traceback__
    assert trace is not None
    assert trace.tb_frame.f_code.co_name == "fail"


# *args and **kwargs


def test_a_function_can_take_all_other_arguments(objects: ModuleType) -> None:
    assert objects.gather(1) == "1 0"
    assert objects.gather(1, 2, 3) == "1 0 2 3"
    assert objects.gather(1, 2, 3, extra=4, b=5, a=6) == "1 4 2 3 b=5 a=6"
    assert objects.gather(first=1, rest=2, named=3) == "1 0 rest=2 named=3"
    assert objects.only_named() == 0
    assert objects.only_named(a=1, b=None) == 2
    assert objects.gather.__text_signature__ == "(first, *rest, extra=0, **named)"
    with pytest.raises(TypeError, match=r"^argument 'rest': item 0: expected int$"):
        objects.gather(1, "x")
    with pytest.raises(TypeError, match=r"^argument 'named': a value: expected int$"):
        objects.gather(1, x="x")
    with pytest.raises(TypeError, match=r"^gather\(\) got multiple values for argument 'first'$"):
        objects.gather(1, first=1)
    with pytest.raises(TypeError, match=r"^gather\(\) missing required argument 'first'$"):
        objects.gather()
    with pytest.raises(TypeError, match=r"^only_named\(\) takes at most 0 positional arguments \(1 given\)$"):
        objects.only_named(1)


# Lifetimes


def test_a_loop_with_ten_million_temporaries_holds_steady_memory(objects: ModuleType) -> None:
    objects.temporaries(1_000_000)  # which also fills the store of freed memory that the address sanitizer keeps
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    assert objects.temporaries(10_000_000) == 10_000_000 * 1_499.5 + 0
    unit = 1 if sys.platform == "darwin" else 1024
    assert (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) * unit < 5_000_000


def test_an_object_cannot_be_used_after_its_frame(objects: ModuleType, misuse: ModuleType) -> None:
    for function in (objects.escape_frame, misuse.use_released):
        with pytest.raises(ReferenceError, match=r"^Blood used a Python object after the call or frame"):
            function()
    with pytest.raises(AttributeError, match="missing"):
        objects.fail_in_frame()


def test_an_object_can_be_kept_until_it_is_released(objects: ModuleType, misuse: ModuleType) -> None:
    value = SimpleNamespace()
    before = sys.getrefcount(value)
    assert objects.keep_and_release(value) == [value, value]
    with pytest.raises(ValueError, match="it was None"):
        objects.keep_and_release(None)
    number = misuse.keep(value)
    assert sys.getrefcount(value) == before + 1
    misuse.kept(number, False)
    misuse.kept(number, True)
    assert sys.getrefcount(value) == before
    for last in (False, True):
        with pytest.raises(ReferenceError, match=r"^Blood used an object that it didn't keep$"):
            misuse.kept(number, last)
    assert misuse.keep_many(3) is None


# Mistakes in Blood code


def test_raw_operations_on_objects_check_what_they_are_given(misuse: ModuleType) -> None:
    for which in range(8):
        with pytest.raises(ReferenceError):
            misuse.mix_stale(which)
    with pytest.raises(TypeError, match=r"^Blood called an object without a tuple and a dict$"):
        misuse.call_raw(print, [], {})
    with pytest.raises(TypeError, match=r"^Blood called an object without a tuple and a dict$"):
        misuse.call_raw(print, (), [])
    for items in (list[int](), ()):
        with pytest.raises(IndexError):
            misuse.item_raw(items, 0)
    with pytest.raises(SystemError):
        misuse.freeze_raw(1)
    with pytest.raises(TypeError, match=r"^Blood used an object as an iterator that isn't one$"):
        misuse.next_raw([])
    assert misuse.caught_nothing() is True


# Memory and threads


def _calls(objects: ModuleType, value: object) -> list[Callable[[], object]]:
    """Calls that use every operation, some of which fail."""
    shape = SimpleNamespace(members=[(1, 2.0), "Empty", "text", 1], label="four")
    return [
        lambda: objects.echo_dict({"a": [1, 2], "b": []}),
        lambda: objects.echo_lists([["text" * 10], ["x"]]),
        lambda: objects.echo_set({1, 2}),
        lambda: objects.echo_two((1, "two")),
        lambda: objects.echo_objects([value, value]),
        lambda: objects.echo_shape(shape),
        lambda: objects.echo_settings({"name": "a", "sizes": [1, 2]}),
        lambda: objects.echo_list([1, value]),
        lambda: objects.gather(1, 2, 3, a=4),
        lambda: objects.gather(1, value),
        lambda: objects.gather(*range(40)),
        lambda: objects.call_with(_arguments, {"k": value}),
        lambda: objects.about([value]),
        lambda: objects.is_a(value, "int"),
        lambda: objects.total([1, 2, 3]),
        lambda: objects.why(lambda: 1 / 0),
        lambda: objects.raise_built_in("ValueError", "x"),
        lambda: objects.keep_and_release(value),
        lambda: objects.temporaries(3),
        lambda: objects.fail_in_frame(),
        lambda: objects.set_attribute(value, "name", 1),
        lambda: objects.set_at({}, "a", value),
        lambda: objects.attribute(value, "missing"),
        lambda: objects.joined(["a", "b"]),
    ]


def test_objects_are_not_kept_and_use_no_memory(objects: ModuleType) -> None:
    value = SimpleNamespace()
    calls = _calls(objects, value)

    def run(times: int) -> None:
        for _ in range(times // 10):
            for call in calls:
                attempt(call)

    check_that_nothing_is_kept(run, (value,))


def test_objects_that_run_out_of_memory_raise_memory_error(objects: ModuleType, misuse: ModuleType) -> None:
    number = misuse.keep(None)
    failures = 0
    for call in (
        *_calls(objects, SimpleNamespace()),
        lambda: misuse.keep_many(40),
        lambda: misuse.keep_briefly(None, 40),
        lambda: misuse.kept(number, False),
    ):
        for allocation in range(80):
            failures += fails_without_memory(partial(attempt_but_memory, call), allocation)
    assert failures > 100  # not in every call, as Python keeps some memory to use again


def test_eight_threads_can_use_objects_at_once(objects: ModuleType) -> None:
    def work(number: int) -> None:
        for i in range(500):
            expected = {str(number): [i, number]}
            assert objects.echo_dict(expected) == expected
            assert objects.temporaries(20) == sum(range(1000, 1020))

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(work, range(8)))
