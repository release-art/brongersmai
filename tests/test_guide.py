"""The examples of PyO3's guide for classes that `test_classes.py` has no equivalent of."""

import inspect
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest


def test_a_number_can_do_everything_an_int_does(sink: ModuleType) -> None:
    number: Any = sink.Wrapping

    def hash_djb2(text: str) -> object:
        n = number(0)
        five = number(5)
        for x in text:
            n = number(ord(x)) + ((n << five) - n)
        return n

    assert hash_djb2("l50_50") == number(-1152549421)
    assert hash_djb2("logo") == number(3327403)
    assert hash_djb2("horizon") == number(1097468315)
    assert number(12345234523452) == number(1498514748)

    seven, thirteen = number(7), number(13)
    results = [thirteen + seven, thirteen - seven, thirteen * seven, thirteen / seven, thirteen // seven]
    assert [int(each) for each in results] == [20, 6, 91, 1, 1]
    results = [thirteen << seven, thirteen >> number(1), thirteen ^ seven, thirteen | seven, thirteen & seven]
    assert [int(each) for each in results] == [1664, 6, 10, 15, 5]
    assert [int(each) for each in (-seven, +seven, abs(-seven), ~seven)] == [-7, 7, 7, -8]
    assert (seven**2, pow(seven, 2, 10)) == (49, 9)
    assert (int(seven), float(seven), complex(seven)) == (7, 7.0, 7 + 0j)
    assert (bool(seven), bool(number(0))) == (True, False)


def test_a_number_can_be_compared_and_shown(sink: ModuleType) -> None:
    number: Any = sink.Wrapping
    assert number(13) > number(7)
    assert number(13) >= number(7)
    assert number(7) < number(13)
    assert number(7) <= number(7)
    assert number(7) != number(13)
    assert len({number(7), number(7), number(13)}) == 2
    assert (str(number(1337)), repr(number(1337))) == ("1337", "Wrapping(1337)")

    class Named(number):
        pass

    assert repr(Named(1)).endswith("Named(1)")


def test_a_number_refuses_what_it_cannot_do(sink: ModuleType) -> None:
    number: Any = sink.Wrapping
    for divide in (lambda: number(1) / number(0), lambda: number(1) // number(0)):
        with pytest.raises(ZeroDivisionError):
            divide()
    for shift in (lambda: number(1) << number(-1), lambda: number(1) >> number(-1)):
        with pytest.raises(ValueError, match="NegativeShift"):
            shift()


def test_three_classes_can_derive_from_each_other(sink: ModuleType) -> None:
    both, all_three = sink.Sub(), sink.SubSub()
    assert (both.first, both.method1(), both.method2()) == (10, 10, 150)
    assert (all_three.method1(), all_three.method2(), all_three.method4()) == (10, 150, 3000)
    assert all_three.values() == (10, 15, 20)
    assert all_three.double_values() is None
    assert all_three.values() == (20, 30, 40)
    assert isinstance(all_three, sink.Base)
    assert not isinstance(both, sink.SubSub)


def test_a_class_can_have_an_initialiser(sink: ModuleType) -> None:
    assert sink.Prefilled({"a": 1}, b=2) == {"a": 1, "b": 2, "my_key": "always insert this key"}


def test_a_constructor_can_use_the_class_that_is_called(sink: ModuleType) -> None:
    class Concrete(sink.Abstract):
        a_class_attr = SimpleNamespace()
        another = SimpleNamespace()

    assert Concrete().found is Concrete.a_class_attr
    assert Concrete(name="another").found is Concrete.another
    assert str(inspect.signature(sink.Abstract)) == "(name='a_class_attr')"
    with pytest.raises(AttributeError):
        sink.Abstract()


def test_an_instance_can_be_a_descriptor_and_refuse_to_be_hashed(sink: ModuleType) -> None:
    class Concrete(sink.Abstract):
        a_class_attr = None

    class Owner:
        described: Any = Concrete()
        seen = 0

    owner = Owner()
    owner.described = 5
    assert (owner.described, owner.seen) == ("of Owner", 5)
    with pytest.raises(TypeError, match="unhashable"):
        hash(sink.Abstract.__new__(Concrete))


def test_a_method_can_take_every_kind_of_argument(sink: ModuleType) -> None:
    described = sink.Described()
    text = described.method(44, False, "World", 666, x=44, y=55)
    assert text == "num=44 (was -1), py_args=[False, 'World', 666], name=Hello, py_kwargs={'x': 44, 'y': 55}"
    assert described.method(num=-1, name="World") == "num=-1 (was 44), py_args=[], name=World, py_kwargs={}"
    assert str(inspect.signature(sink.Described)) == "(num=-1)"
    assert str(inspect.signature(described.method)) == "(num=10, *py_args, name='Hello', **py_kwargs)"


def test_an_enum_can_have_an_order_numbers_and_another_name(sink: ModuleType) -> None:
    answer: Any = sink.RenamedEnum
    assert (int(answer.Maybe), str(answer.Yes), repr(answer.No)) == (10, "42", "RenamedEnum.No")
    assert answer.No < answer.Maybe
    assert answer.Yes > answer.Maybe
    assert (answer.Yes <= answer.Maybe, answer.No == answer.Yes) == (False, False)


def test_the_constructors_of_an_enum_can_have_defaults(sink: ModuleType) -> None:
    shaped: Any = sink.Shaped
    assert shaped.Circle().radius == 1.0
    square = shaped.Rectangle(width=1, height=2)
    assert isinstance(square, shaped)
    assert (square.width, square.height) == (1, 2)
    hexagon = shaped.RegularPolygon(6)
    assert (hexagon.side_count, hexagon.radius) == (6, 1)
    assert str(inspect.signature(shaped.RegularPolygon)) == "(side_count, /, radius=1.0)"
    for wrong in (lambda: shaped.Rectangle(1, 2), lambda: shaped.RegularPolygon(side_count=6)):
        with pytest.raises(TypeError):
            wrong()


def test_an_iterator_can_return_a_value(sink: ModuleType) -> None:
    returning = sink.Returning(2)
    assert (next(returning), next(returning)) == (1, 0)
    with pytest.raises(StopIteration) as stopped:
        next(returning)
    assert stopped.value.value == "done"
    assert list(sink.Returning(2)) == [1, 0]
