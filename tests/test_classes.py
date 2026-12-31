"""Classes in a Blood extension, by the examples of PyO3's guide. `test_shim.py` runs all of this again."""

import asyncio
import copy
import gc
import importlib
import inspect
import operator
import pickle
import sys
import weakref
from collections.abc import Callable
from functools import partial
from types import ModuleType
from typing import Any

import pytest

from tests.memory import attempt_but_memory, check_that_nothing_is_kept, fails_without_memory


def _same(count: int) -> int:
    return count


# Constructors, fields and methods


def test_a_class_has_a_constructor_fields_and_methods(sink: ModuleType) -> None:
    counter = sink.Counter(3, name="sheep")
    assert (counter.count, counter.label) == (3, "sheep")
    assert (counter.add(), counter.add(5), counter.add(by=1)) == (4, 9, 10)
    assert sink.Counter().count == 0
    with pytest.raises(TypeError, match=r"^__new__\(\) takes at most 2 positional"):
        sink.Counter(1, "a", 2)
    add = sink.Counter.add
    assert type(add).__call__(add, counter, by=0) == 10
    assert repr(counter) == "Counter(10, 'sheep')"


def test_a_field_can_be_set_or_read_only(sink: ModuleType) -> None:
    counter = sink.Counter()
    counter.count = 7
    assert counter.count == 7
    with pytest.raises(TypeError, match=r"^argument 'count': expected int, got str$"):
        counter.count = "seven"
    with pytest.raises(AttributeError):
        counter.label = "other"
    with pytest.raises(AttributeError):
        del counter.count
    assert counter.count == 7


def test_properties_call_methods(sink: ModuleType) -> None:
    counter = sink.Counter(2)
    assert counter.double == 4
    counter.double = 10
    assert counter.count == 5
    del counter.double
    assert counter.count == 0
    assert sink.Counter.double.__doc__ == "Twice the count."


def test_class_methods_static_methods_and_class_attributes(sink: ModuleType) -> None:
    class Loud(sink.Counter):
        pass

    assert sink.Counter.ten().count == 10
    assert type(Loud.ten()) is Loud
    assert sink.Counter.sum([sink.Counter(1), sink.Counter(2)]).count == 3
    assert (sink.Counter.LIMIT, Loud.LIMIT) == (1000, 1000)


def test_errors_of_methods_are_exceptions_of_the_module(sink: ModuleType) -> None:
    counter = sink.Counter(1)
    for call in (lambda: sink.Counter(-1), lambda: counter.add(-5)):
        with pytest.raises(sink.Negative):
            call()
    assert counter.count == -4  # as in PyO3, a method that fails keeps what it changed


def test_a_class_without_a_constructor_refuses_calls(sink: ModuleType) -> None:
    with pytest.raises(TypeError, match=r"has no constructor"):
        sink.Color()


def test_new_needs_a_class(sink: ModuleType) -> None:
    new: Callable[..., Any] = sink.Counter.__new__
    for arguments in ((), (1,), (int,)):
        with pytest.raises(TypeError, match=r"^__new__\(\) needs <class 'kitchen_sink.Counter'> or a subclass first$"):
            new(*arguments)
    assert new(sink.Counter, 4).count == 4


def test_inspect_and_help_know_a_class(sink: ModuleType) -> None:
    assert str(inspect.signature(sink.Counter)) == "(count=0, name='things')"
    assert str(inspect.signature(sink.Counter.add)) == "(self, /, by=1)"
    assert str(inspect.signature(sink.Counter().add)) == "(by=1)"
    assert (sink.Counter.__doc__, sink.Counter.add.__doc__) == ("Counts things.", "Add to it.")
    assert (sink.Counter.__module__, sink.Counter.__name__) == ("kitchen_sink", "Counter")
    assert sink.Counter.count.__doc__ == "How many so far."
    assert inspect.isroutine(sink.Counter.add)


def test_a_method_works_apart_from_its_instance(sink: ModuleType) -> None:
    counter = sink.Counter(1)
    add = counter.add
    assert (add(1), sink.Counter.add(counter, 1), sink.Counter.add(counter, by=1)) == (2, 3, 4)
    assert operator.methodcaller("add", by=2)(counter) == 6
    assert sink.Counter.__dict__["add"].__get__(None, sink.Counter) is sink.Counter.add
    for wrong in (5, None):
        with pytest.raises(TypeError, match=r"^argument 'self': expected Counter, got "):
            sink.Counter.add(wrong)
    with pytest.raises(TypeError):
        sink.Counter.add()


# Values and instances


def test_a_class_is_an_ordinary_parameter_and_result(sink: ModuleType) -> None:
    numbers, named, (one, counter), maybe, text = sink.Session.mixed("end")
    assert [number.value for number in numbers] == [1]
    assert {key: number.value for key, number in named.items()} == {2: 1}
    assert (one.value, counter.count, maybe.value, text) == (1, 3, 1, "end")
    with pytest.raises(TypeError, match=r"^argument 'counters': item 1: expected Counter$"):
        sink.Counter.sum([counter, 1])


def test_instances_are_dropped_when_a_result_fails(sink: ModuleType) -> None:
    for _ in range(3):
        with pytest.raises(TypeError, match=r"unhashable"):
            sink.Session.mixed_with_nonsense()


def test_a_function_can_take_a_class_of_its_own_extension(sink: ModuleType) -> None:
    counter = sink.Counter(4)
    assert (sink.count_of(counter), sink.count_of(None)) == (4, 0)
    twin = importlib.import_module("nested.twin")
    with pytest.raises(
        RuntimeError, match=r"^'kitchen.Counter' isn't in the extension: add it to `classes` in setup.py$"
    ):
        twin.count_of(counter)


def test_classes_share_the_exception_for_an_error(sink: ModuleType) -> None:
    for make in (sink.Counter, sink.Countdown):
        with pytest.raises(sink.Negative):
            make(-1)


def test_services_that_disagree_about_an_error_are_refused(sink: ModuleType) -> None:
    message = r"^kitchen.Disagreed needs the same `base` in `@py.Module\(..\)` and in `@py.Methods\(..\)`$"
    with pytest.raises(TypeError, match=message):
        importlib.import_module("clash")


def test_a_value_in_use_is_refused(sink: ModuleType) -> None:
    counter = sink.Counter(1)
    uses: tuple[Callable[[int], object], ...] = (
        lambda _: counter.add(),
        lambda _: counter.count,
        lambda _: setattr(counter, "count", 1),
        lambda _: sink.Counter.sum([counter]),
        lambda _: sink.Counter.first(counter),
        lambda _: sink.count_of(counter),
    )
    for use in uses:
        with pytest.raises(RuntimeError, match=r"already borrowed$"):
            counter.call_back(use)
    assert counter.call_back(_same) == 1
    assert counter.add() == 2


def test_a_value_in_use_is_not_read_as_something_else(sink: ModuleType) -> None:
    number = sink.Number(1)
    which = sink.Session.which
    assert (which(number), which([number]), which([1]), which(1)) == ("one", "listed", "any", "any")
    for argument in (number, [number]):
        with pytest.raises(RuntimeError, match=r"already borrowed$"):
            number.lend(partial(which, argument))


def test_update_changes_an_instance_from_outside(sink: ModuleType) -> None:
    number = sink.Number(4)
    with pytest.raises(RuntimeError, match=r"^argument 'number': already borrowed$"):
        sink.Session.grow(number, True)
    assert (sink.Session.grow(number, False), number.value) == (8, 8)
    with pytest.raises(TypeError, match=r"^argument 'number': expected Number, got int$"):
        sink.Session.grow(4, False)


def test_a_method_can_release_the_gil_and_crash(sink: ModuleType) -> None:
    session = sink.Session()
    session.crash()
    with session:
        pass
    session.__enter__()
    with pytest.raises(sink.BloodTrap):
        session.crash()
    with pytest.raises(RuntimeError, match=r"^already borrowed$"):  # its value is gone
        session.crash()


def test_a_class_that_the_extension_lacks_is_an_error(sink: ModuleType) -> None:
    message = "^'kitchen.Stranger' isn't in the extension: add it to `classes` in setup.py$"
    for call in (sink.Session.stranger, lambda: sink.Session.know(1), lambda: sink.Session.know([])):
        with pytest.raises(RuntimeError, match=message):
            call()


def test_many_instances_can_live_at_once(sink: ModuleType) -> None:
    instances = [sink.Number(i) for i in range(200_000)]
    assert sum(number.value for number in instances) == sum(range(200_000))
    del instances
    assert [number.value for number in sink.Session.all(70_000)] == list(range(70_000))
    assert len(sink.Session.many(60_000)) == 60_000
    with pytest.raises(OverflowError, match=r"^too many instances at once: return `py.Of` instead$"):
        sink.Session.many(70_000)
    assert len(sink.Session.many(60_000)) == 60_000


def test_calls_and_instances_keep_nothing(sink: ModuleType) -> None:
    text = "héllo wörld, longer than the 23 bytes Blood keeps in place"
    values = (text, sink.Counter, sink.Counter.add, sink.Number, sink.Figure.Circle, sink.Node)

    def make_cycle() -> None:
        node = sink.Node(text)
        node.add("me", node)
        node.link(node)
        node.put(sink.Holder.Something(node))

    def add_during_a_call(counter: Any) -> None:
        def add(_: int) -> object:
            return counter.add()

        counter.call_back(add)

    def run(times: int) -> None:
        for _ in range(times // 10):
            counter = sink.Counter(1, text)
            counter.add()
            counter.note = counter
            attempt_but_memory(counter.add, "x")
            attempt_but_memory(add_during_a_call, counter)
            attempt_but_memory(sink.Counter, "x")
            attempt_but_memory(sink.Session.mixed_with_nonsense)
            sink.Session.mixed(text)
            number = sink.Number(1)
            number += number
            sink.Figure.Circle(1.0).area()
            make_cycle()
            sink.Traced(text)
            gc.collect(0)  # so that only one cycle is alive at once

    check_that_nothing_is_kept(run, values)


# Operators and protocols


def test_operators_work_both_ways_round(sink: ModuleType) -> None:
    two, three = sink.Number(2), sink.Number(3)
    assert (two + three).value == 5
    assert (two + two).value == 4
    assert (10 + two).value == 12
    same = two
    same += three
    assert same is two
    assert two.value == 5
    with pytest.raises(TypeError, match=r"unsupported operand"):
        _ = two + "three"
    with pytest.raises(TypeError):
        _ = "three" + two
    assert sink.Number.__add__(two, "three") is NotImplemented
    assert sink.Number.__add__("two", three) is NotImplemented


def test_an_operator_hides_no_other_error_than_an_argument_that_does_not_fit(sink: ModuleType) -> None:
    three = sink.Number(3)
    assert (three - 1).value == 2
    with pytest.raises(ValueError, match="not a number"):
        _ = three - "one"
    with pytest.raises(RuntimeError, match="argument 'other': already borrowed"):
        three.lend(lambda: sink.Number(1) + three)


def test_an_instance_cannot_change_to_a_class_with_other_values(sink: ModuleType) -> None:
    class Mine(sink.Number):
        pass

    number: Any = sink.Number(3)
    for other in (sink.Animal, sink.Wrapping, Mine):
        with pytest.raises(TypeError, match="__class__ assignment"):
            number.__class__ = other
    assert number.value == 3


def test_comparisons_and_hashes(sink: ModuleType) -> None:
    assert sink.Number(1) == sink.Number(1)
    assert sink.Number(1) != sink.Number(2)
    assert sink.Number(1) != "one"
    assert {sink.Number(1), sink.Number(1), sink.Number(2)} == {sink.Number(1), sink.Number(2)}
    assert sink.Numbers(1) < sink.Numbers(1, 2)
    assert sink.Numbers(1, 2) > sink.Numbers(1)
    with pytest.raises(TypeError):
        _ = sink.Numbers(1) < 2


def test_a_class_can_be_a_container(sink: ModuleType) -> None:
    numbers = sink.Numbers(5, 6, 7)
    assert (len(numbers), numbers[1], 6 in numbers, 8 in numbers) == (3, 6, True, False)
    numbers[1] = 60
    del numbers[0]
    assert (numbers[0], numbers[1], len(numbers)) == (60, 7, 2)
    for use in (lambda: numbers[2], lambda: operator.setitem(numbers, 2, 1), lambda: operator.delitem(numbers, 2)):
        with pytest.raises(sink.OutOfRange):
            use()
    assert issubclass(sink.OutOfRange, IndexError)
    assert not sink.Numbers()
    assert numbers


def test_missing_attributes_can_be_made_up(sink: ModuleType) -> None:
    numbers = sink.Numbers(5)
    assert numbers.first == 5
    assert not hasattr(numbers, "second")


def test_iterators_end(sink: ModuleType) -> None:
    assert list(sink.Countdown(3)) == [2, 1, 0]
    assert list(sink.Numbers(4, 5)) == [1, 0]
    countdown = sink.Countdown(1)
    assert iter(countdown) is countdown
    assert (next(countdown), next(countdown, None)) == (0, None)


def test_asynchronous_iterators_end(sink: ModuleType) -> None:
    async def collect() -> list[int]:
        return [left async for left in sink.Countdown(3)]

    assert asyncio.run(collect()) == [2, 1, 0]


def test_an_instance_can_be_called(sink: ModuleType) -> None:
    @sink.Traced
    def join(*parts: str, sep: str = "") -> str:
        return sep.join(parts)

    assert (join("a", "b"), join("a", "b", sep="-"), join()) == ("ab", "a-b", "")
    assert join.calls == 3
    assert join.__wrapped__("x") == "x"
    join.__wrapped__ = len
    assert join([1, 2]) == 2
    with pytest.raises(TypeError):
        join(1)


def test_a_function_that_calls_itself_through_an_instance(sink: ModuleType) -> None:
    @sink.Traced
    def countdown(n: int) -> int:
        return countdown(n - 1) if n else 0

    assert (countdown(5), countdown.calls) == (0, 6)


def test_context_managers_see_exceptions(sink: ModuleType) -> None:
    session = sink.Session()
    with session as number:
        assert (number, session.open) == (1, True)
    assert not session.open
    with session:
        raise KeyError
    with pytest.raises(ValueError, match=r"x"), session:
        raise ValueError("x")


# Enums


def test_an_enum_without_fields_has_constants(sink: ModuleType) -> None:
    assert (repr(sink.Color.Red), repr(sink.Color.GREEN)) == ("Color.Red", "Color.GREEN")
    assert isinstance(sink.Color.Red, sink.Color)
    assert sink.Figure.opposite(sink.Color.Red) is sink.Color.GREEN
    assert sink.Color.Red != sink.Color.GREEN
    assert {sink.Color.Red: 1}[sink.Figure.opposite(sink.Color.GREEN)] == 1
    assert sink.Color.__doc__ == "A colour."


def test_an_enum_with_fields_has_subclasses(sink: ModuleType) -> None:
    circle, rectangle, nothing = sink.Figure.Circle(radius=2), sink.Figure.Rectangle(2, 3), sink.Figure.Nothing()
    assert (circle.radius, rectangle._0, rectangle._1) == (2, 2, 3)
    assert (circle.area(), rectangle.area(), nothing.area()) == (12, 6, 0)
    assert isinstance(circle, sink.Figure)
    assert type(sink.Figure.unit()) is sink.Figure.Rectangle
    assert (sink.Figure.Circle.__qualname__, sink.Figure.Circle.__doc__) == ("Figure.Circle", "Round.")
    assert str(inspect.signature(sink.Figure.Circle)) == "(radius)"
    with pytest.raises(AttributeError):
        circle.radius = 3
    with pytest.raises(TypeError):
        sink.Figure()


def test_an_enum_can_be_matched(sink: ModuleType) -> None:
    figure: Any = sink.Figure

    def name(value: object) -> str:
        match value:
            case figure.Circle(1.0):
                return "a small circle"
            case figure.Circle():
                return "a circle"
            case figure.Rectangle(2.0, 3.0):
                return "a rectangle"
            case _:
                return "something else"

    figures = figure.Circle(1), figure.Circle(2), figure.Rectangle(2, 3), figure.Rectangle(3, 2), figure.Nothing()
    names = [name(each) for each in figures]
    assert names == ["a small circle", "a circle", "a rectangle", "something else", "something else"]


def test_a_variant_made_by_the_wrong_class_has_no_fields(sink: ModuleType) -> None:
    mixed = sink.Figure.Circle.__new__(sink.Figure.Rectangle, 2.0)
    assert (mixed._0, mixed.area()) == (None, 12)


# Inheritance


def test_a_class_can_derive_from_another(sink: ModuleType) -> None:
    dog = sink.Dog("Rex")
    assert isinstance(dog, sink.Animal)
    assert (dog.legs, dog.walk(), sink.Animal.walk(dog)) == (4, "Rex walks on 4 legs", "on 4 legs")
    assert sink.Animal(2).walk() == "on 2 legs"


def test_an_attribute_keeps_the_rule_of_its_type(sink: ModuleType) -> None:
    animal = sink.Animal(2)
    animal.legs = 3
    with pytest.raises(ValueError, match=r"argument 'legs': expected Legs \(self <= 100\)"):
        animal.legs = 101
    assert animal.legs == 3
    with pytest.raises(ValueError, match="argument 'legs': expected Legs"):
        sink.Animal(101)
    with pytest.raises(ValueError, match=r"argument 'side_count': expected Sides \(self >= 3\)"):
        sink.Shaped.RegularPolygon(2)


def test_a_class_can_derive_from_a_built_in_one(sink: ModuleType) -> None:
    registry = sink.Registry()
    registry.put("a", 1)
    registry["b"] = 2
    assert registry == {"a": 1, "b": 2}
    assert registry.changes == 1
    assert isinstance(registry, dict)


def test_python_can_derive_from_a_class(sink: ModuleType) -> None:
    class Loud(sink.Counter):
        def __new__(cls, count: int, extra: str) -> "Loud":
            base: Any = super()
            new = base.__new__(cls, count)
            new.extra = extra
            return new

        def add(self, by: int = 1) -> int:
            base: Any = super()
            return base.add(by * 100)

    loud = Loud(1, "x")
    assert (loud.add(), loud.extra, loud.count) == (101, "x", 101)
    assert sink.Counter.sum([loud, loud]).count == 202


def test_a_missing_value_is_an_error(sink: ModuleType) -> None:
    message = "^the constructor of a class based on 'Animal' must return a value for that class too$"
    ghost = sink.Dog.broken()
    with pytest.raises(TypeError, match=message):
        _ = ghost.legs
    halfway = sink.Animal.__new__(sink.Dog, 3)
    assert halfway.legs == 3
    with pytest.raises(TypeError, match=r"'Dog'"):
        halfway.walk()


# Python objects in values, garbage collection and weak references


def test_an_instance_keeps_the_objects_in_its_value(sink: ModuleType) -> None:
    class Thing:
        pass

    thing = Thing()
    seen = weakref.ref(thing)
    node = sink.Node(thing)
    del thing
    assert node.next is seen()
    node.link(None)
    assert (node.next, seen()) == (None, None)
    before = sys.getrefcount(Thing)
    for _ in range(100):
        node.link(Thing())
    assert sys.getrefcount(Thing) == before + 1


def test_cycles_through_instances_are_collected(sink: ModuleType) -> None:
    first, second = sink.Node(), sink.Node()
    first.link(second)
    second.add("back", first)
    second.put(sink.Holder.Something(first))
    seen = [weakref.ref(first), weakref.ref(second)]
    del first
    gc.collect()
    assert all(node() is not None for node in seen)
    assert second.count() == 1
    del second
    gc.collect()
    assert [node() for node in seen] == [None, None]


def test_an_instance_keeps_the_objects_in_types_that_are_not_classes(sink: ModuleType) -> None:
    callbacks = sink.Callbacks()
    callbacks.add("one", lambda: 1)
    callbacks.add("two", lambda: 2)
    assert callbacks.call() == [("one", 1), ("two", 2)]
    assert callbacks.last()() == 2
    seen = weakref.ref(callbacks.last())
    callbacks.add("me", callbacks.call)
    del callbacks
    gc.collect()
    assert seen() is None


def test_the_garbage_collector_sees_what_an_instance_holds(sink: ModuleType) -> None:
    held, node = [object()], sink.Node()
    node.add("held", held)
    keeper = next(each for each in gc.get_referrers(held) if type(each).__module__ == "brongersmai")
    assert any(each is keeper for each in gc.get_referrers(type(keeper)))


def test_a_value_can_lose_its_object(sink: ModuleType) -> None:
    node = sink.Node()
    node.misuse(object())
    with pytest.raises(ReferenceError, match=r"^Blood used an object that it didn't keep$"):
        _ = node.next


def test_instances_can_have_a_dict_and_weak_references(sink: ModuleType) -> None:
    counter = sink.Counter()
    counter.note = "mine"
    assert vars(counter) == {"note": "mine"}
    gone: list[object] = []
    reference = weakref.ref(counter, gone.append)
    del counter
    assert gone == [reference]
    number = sink.Number(1)
    with pytest.raises(AttributeError):
        number.note = "mine"
    with pytest.raises(TypeError, match=r"weak reference"):
        weakref.ref(number)


def test_an_instance_can_be_dropped_during_a_call_on_itself(sink: ModuleType) -> None:
    holder = [sink.Counter(5)]

    def drop(count: int) -> int:
        holder.clear()
        gc.collect()
        return count

    assert holder[0].call_back(drop) == 5
    assert not holder


def test_an_instance_can_be_dropped_while_an_exception_is_raised(sink: ModuleType) -> None:
    def fail() -> None:
        _counter = sink.Counter()
        raise ValueError("mine")

    with pytest.raises(ValueError, match=r"^mine$"):
        fail()


def test_instances_cannot_be_copied_or_pickled(sink: ModuleType) -> None:
    for use in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError, match=r"cannot pickle"):
            use(sink.Number(1))


def test_an_extension_can_be_imported_twice(sink: ModuleType) -> None:
    name = "kitchen_sink"
    first = sys.modules.pop(name)
    try:
        second = importlib.import_module(name)
        assert second.Counter is not first.Counter
        assert (second.Counter(2).add(), first.Counter(1).add()) == (3, 2)
        with pytest.raises(TypeError):
            second.Counter.sum([first.Counter(1)])
    finally:
        sys.modules[name] = first


def test_a_use_that_runs_out_of_memory_raises_memory_error(sink: ModuleType) -> None:
    counter, node, animal = sink.Counter(1), sink.Node([]), sink.Animal(2)
    method, circle, ghost = sink.Counter.add, sink.Figure.Circle, sink.Dog.broken()
    calls: list[Callable[[], object]] = [
        lambda: sink.Counter(2**40, "text"),
        lambda: counter.add,
        lambda: counter.sum([counter]),
        lambda: sink.Session.mixed("text"),
        lambda: attempt_but_memory(sink.Session.mixed_with_nonsense),
        lambda: attempt_but_memory(sink.Session.know, 1),
        lambda: attempt_but_memory(sink.Session.stranger),
        lambda: attempt_but_memory(getattr, ghost, "legs"),
        lambda: node.link(node),
        lambda: node.add("a", node),
        lambda: node.next,
        lambda: circle(1.5).area(),
        lambda: method(counter, by=2**40),
        lambda: attempt_but_memory(method),
        lambda: attempt_but_memory(sink.Counter.__new__, int),
        lambda: animal.walk(),
    ]
    failures = 0
    for call in calls:
        for allocation in range(100):
            failures += fails_without_memory(partial(attempt_but_memory, call), allocation)
    assert failures > 100  # not in every call, as Python keeps some memory to use again
    assert sink.Counter.sum([counter]).count == counter.count
