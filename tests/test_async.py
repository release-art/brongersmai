"""Functions that Python awaits: calls, the threads they run on, asynchronous generators and input streams."""

import asyncio
import gc
import importlib
import inspect
import shutil
import sys
import threading
import weakref
from collections.abc import AsyncGenerator, AsyncIterable, Callable, Coroutine
from functools import partial
from pathlib import Path
from types import ModuleType
from typing import Any, TypeVar

import pytest

from tests.conftest import ASYNC_THREADS
from tests.memory import attempt_but_memory, check_that_nothing_is_kept, fails_without_memory
from tests.test_functions import fresh

T = TypeVar("T")
CRASH = r"^trap: bounds_check in "
LONG = 600_000  # in milliseconds: longer than any test may take


@pytest.fixture(scope="session")
def waiting(sink: ModuleType) -> ModuleType:
    """The submodule with functions to wait for."""
    return sink.waiting


def run(main: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine that ends soon, and leaves no task behind."""

    async def alone() -> T:
        # In debug mode, asyncio logs what a busy computer delays, and pytest keeps every record in memory.
        asyncio.get_running_loop().slow_callback_duration = 60
        async with asyncio.timeout(60):
            result = await main
            while len(asyncio.all_tasks()) > 1:
                await asyncio.sleep(0)
            return result

    return asyncio.run(alone())


async def collect(values: AsyncIterable[T]) -> list[T]:
    return [value async for value in values]


async def up_to(count: int, error: BaseException | None = None) -> AsyncGenerator[int, None]:
    """The numbers up to `count`, and then an error."""
    for number in range(count):
        yield number
    try:
        if error:
            raise error
    finally:
        del error  # its traceback refers to this frame


class Endless:
    """A stream that has ones, and then nothing for ever. It knows whether it was told to stop."""

    def __init__(self, ones: int) -> None:
        self.left = ones
        self.stopped = False

    def __aiter__(self) -> "Endless":
        return self

    async def __anext__(self) -> int:
        if self.left == 0:
            try:
                await asyncio.sleep(LONG)
            finally:
                self.stopped = True
        self.left -= 1
        return 1


# Calls


def test_a_function_can_be_awaited(waiting: ModuleType) -> None:
    async def main() -> None:
        assert await waiting.nap(1) == "you"
        assert await waiting.nap(1, who="me") == "me"
        assert await asyncio.gather(*(waiting.nap(1) for _ in range(20))) == ["you"] * 20

    run(main())
    assert str(inspect.signature(waiting.nap)) == "(ms, who='you')"
    assert waiting.nap.__doc__ == "Sleep for `ms` milliseconds, and return `who`."


def test_a_call_does_nothing_until_it_is_awaited(sink: ModuleType) -> None:
    tally = sink.Tally(1)
    coroutine = tally.add(1)
    assert inspect.iscoroutine(coroutine)
    assert coroutine.__qualname__ == "add"
    coroutine.close()
    assert tally.count == 1


def test_wrong_arguments_fail_as_in_a_python_coroutine(waiting: ModuleType) -> None:
    with pytest.raises(TypeError, match=r"^nap\(\) missing required argument 'ms'$"):
        waiting.nap()
    with pytest.raises(TypeError, match=r"^argument 'ms': expected int, got str$"):
        run(waiting.nap("1"))


def test_errors_and_crashes_are_raised_where_the_call_is_awaited(waiting: ModuleType) -> None:
    with pytest.raises(BaseException, match=CRASH):
        run(waiting.crash())
    with pytest.raises(RuntimeError) as raised:  # what Python makes of a `StopIteration` in a coroutine
        run(waiting.end())
    assert isinstance(raised.value.__cause__, waiting.Ended)


@pytest.mark.parametrize("name", ["nap", "nap_in_tasks", "work"])
def test_a_cancelled_call_ends_at_once(waiting: ModuleType, name: str) -> None:
    arguments = () if name == "work" else (LONG,)

    async def main() -> None:
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.1):
                await getattr(waiting, name)(*arguments)

    run(main())


def test_python_waits_for_a_cancelled_call_however_often_it_is_cancelled(waiting: ModuleType) -> None:
    async def main() -> None:
        numbers = waiting.stubborn(Endless(0))
        assert await anext(numbers) == 0
        job = numbers.ag_frame.f_locals["job"]
        task = asyncio.create_task(collect(numbers))
        for _ in range(3):
            await asyncio.sleep(0.01)
            assert not task.done()
            task.cancel()
        assert job.feed(1) is True
        with pytest.raises(asyncio.CancelledError):
            await task

    run(main())


# Threads


def test_calls_share_the_extension_s_own_threads(sink: ModuleType, waiting: ModuleType) -> None:
    async def main() -> None:
        tally = sink.Tally()
        naps = [asyncio.create_task(waiting.nap(LONG)) for _ in range(ASYNC_THREADS - 1)]
        assert await waiting.nap(1) == "you"
        naps.append(asyncio.create_task(waiting.nap(LONG)))
        await asyncio.sleep(0)
        with pytest.raises(TimeoutError):  # no thread is left, so it never begins
            async with asyncio.timeout(0.01):
                await tally.add(1)
        assert await asyncio.to_thread(int) == 0
        assert await collect(waiting.numbers(3)) == [0, 1, 2]
        assert await waiting.total(up_to(3)) == (3, False)
        for nap in naps:
            nap.cancel()
        await asyncio.wait(naps)
        assert await tally.add(2) == 2

    run(main())


# Methods


def test_calls_that_only_read_an_instance_leave_it_free(sink: ModuleType) -> None:
    async def main() -> None:
        tally = sink.Tally(1_000)
        one, other = tally.countdown(), tally.countdown()
        assert [(await anext(one)).count, (await anext(other)).count] == [1_000, 1_000]
        assert await tally.add(1) == 1_001
        assert (await anext(one)).count == 999
        await one.aclose()
        await other.aclose()

    run(main())


def test_an_instance_is_in_use_until_a_call_that_changes_it_ends(sink: ModuleType) -> None:
    async def main() -> None:
        tally = sink.Tally(1)
        change = asyncio.create_task(tally.add(1, LONG))
        with pytest.raises(RuntimeError, match=r"^already borrowed$"):
            while tally.count:
                await asyncio.sleep(0)
        change.cancel()
        with pytest.raises(asyncio.CancelledError):
            await change
        assert tally.count == 2

    run(main())


def test_a_class_can_have_the_asynchronous_protocols(sink: ModuleType) -> None:
    async def main() -> None:
        tally = await sink.Tally.make(3)
        assert await collect(tally) == [2, 1, 0]
        async with tally as same:
            assert same is tally
        assert tally.count == -1
        assert [one.count async for one in sink.Tally(2).countdown()] == [2, 1]

    run(main())


# Generators


@pytest.mark.parametrize("count", [0, 1, 64, 65, 10_000])
def test_a_function_can_be_an_asynchronous_generator(waiting: ModuleType, count: int) -> None:
    numbers = waiting.numbers(count)
    assert inspect.isasyncgen(numbers)
    assert run(collect(numbers)) == list(range(count))


@pytest.mark.parametrize(("setting", "message"), [("fail_at", r"^Late { at: 70 }$"), ("crash_at", CRASH)])
def test_a_generator_yields_all_that_came_before_an_error(waiting: ModuleType, setting: str, message: str) -> None:
    async def main() -> None:
        numbers = waiting.numbers(100, **{setting: 70})
        assert [await anext(numbers) for _ in range(70)] == list(range(70))
        with pytest.raises(BaseException, match=message):
            await anext(numbers)

    run(main())


def test_a_generator_stops_when_nobody_wants_more(waiting: ModuleType) -> None:
    async def main() -> None:
        numbers = waiting.numbers(2**60)
        async for number in numbers:
            if number == 100:
                break
        await numbers.aclose()
        waits = waiting.one_and_wait()
        assert await anext(waits) == 1
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await anext(waits)
        async for _ in waiting.numbers(2**60):
            break  # asyncio closes it

    run(main())


# Input streams


def test_a_function_can_read_an_asynchronous_iterable(waiting: ModuleType) -> None:
    async def main() -> None:
        assert await waiting.total(up_to(0)) == (0, False)
        assert await waiting.total(up_to(10_000)) == (sum(range(10_000)), False)
        assert await waiting.total(waiting.numbers(1_000)) == (sum(range(1_000)), False)
        assert await collect(waiting.doubled(up_to(1_000))) == [2 * number for number in range(1_000)]
        assert await waiting.many(*range(16), up_to(1)) == sum(range(16))

    run(main())


def test_a_function_needn_t_read_a_whole_stream(waiting: ModuleType) -> None:
    async def main() -> None:
        assert await waiting.total(up_to(2**60), limit=3) == (3, False)
        stream = Endless(3)
        assert await waiting.total(stream, limit=3) == (3, False)
        assert stream.stopped

    run(main())


def test_a_function_that_ended_takes_nothing_from_a_stream_that_won_t_stop(waiting: ModuleType) -> None:
    async def stubborn() -> AsyncGenerator[int, None]:
        try:
            await asyncio.sleep(LONG)
        except asyncio.CancelledError:
            yield 1

    async def main() -> None:
        assert await waiting.total(stubborn(), limit=0) == (0, False)

    run(main())


@pytest.mark.parametrize("error", [ConnectionError("broken"), asyncio.CancelledError("broken")])
@pytest.mark.parametrize("count", [0, 3, 1_000])
def test_a_stream_that_breaks_never_looks_complete(waiting: ModuleType, count: int, error: BaseException) -> None:
    async def main() -> None:
        with pytest.raises(type(error), match="broken"):
            await waiting.total(up_to(count, error))
        with pytest.raises(type(error), match="broken"):
            await collect(waiting.doubled(up_to(count, error)))

    run(main())


def test_the_function_can_tell_that_a_stream_broke(sink: ModuleType) -> None:
    async def main() -> None:
        tally = sink.Tally()
        with pytest.raises(ConnectionError):
            await tally.add_all(up_to(3, ConnectionError()))
        assert tally.count == -1
        await tally.add_all(up_to(3))
        assert tally.count == 3

    run(main())


def test_a_stream_has_values_of_the_right_type(waiting: ModuleType) -> None:
    with pytest.raises(TypeError, match=r"^argument 'numbers': expected int, got str$"):
        run(waiting.total(waiting_for("text")))
    with pytest.raises(TypeError, match=r"^'async for' requires an object with __aiter__ method, got list$"):
        run(waiting.total([1]))


async def waiting_for(value: T) -> AsyncGenerator[T, None]:
    yield value


def test_a_cancelled_call_stops_its_stream(waiting: ModuleType) -> None:
    async def main() -> None:
        stream = Endless(3)
        with pytest.raises(TimeoutError):
            async with asyncio.timeout(0.05):
                await waiting.total(stream)
        assert stream.stopped

    run(main())


# Memory


def test_calls_keep_nothing(sink: ModuleType, waiting: ModuleType) -> None:
    text, tally = "text " * 2_000, sink.Tally()

    async def main(times: int) -> None:
        # All at once, so that the pool has all its threads from the start.
        await asyncio.gather(*(waiting.nap(20) for _ in range(ASYNC_THREADS)))
        for _ in range(times // 10):
            assert await waiting.nap(0, text) is not None
            with pytest.raises(TypeError):
                await waiting.nap(text)
            await tally.add(1)

    check_that_nothing_is_kept(lambda times: run(main(times)), (text, tally))


def test_streams_keep_nothing(waiting: ModuleType) -> None:
    threads = threading.active_count()

    async def main(times: int) -> None:
        for turn in range(times // 10):
            assert await collect(waiting.doubled(up_to(3))) == [0, 2, 4]
            if turn % 10 == 0:  # slower, as Blood can take 20 ms to notice
                with pytest.raises(ConnectionError):
                    await waiting.total(up_to(3, ConnectionError()))
        while threading.active_count() > threads:  # the last streams' threads are still ending
            await asyncio.sleep(0.01)

    check_that_nothing_is_kept(lambda times: run(main(times)), ())


def test_a_call_that_fails_needs_no_garbage_collector(waiting: ModuleType) -> None:
    async def error_of(call: Coroutine[Any, Any, object]) -> weakref.ref[BaseException]:
        try:
            await call
        except BaseException as error:
            return weakref.ref(error)
        raise AssertionError("the call didn't fail")

    calls: list[Callable[[], Coroutine[Any, Any, object]]] = [
        lambda: waiting.crash(),
        lambda: waiting.total(up_to(3, BrokenError())),
        lambda: collect(waiting.doubled(up_to(3, BrokenError()))),
        lambda: collect(waiting.numbers(3, fail_at=1)),
        lambda: collect(waiting.numbers(3, crash_at=1)),
        lambda: cancel(waiting.nap(LONG)),
        lambda: cancel(waiting.total(Endless(3))),
    ]
    gc.disable()
    try:
        assert [run(error_of(call()))() for call in calls] == [None] * len(calls)
    finally:
        gc.enable()


class BrokenError(Exception):
    """Built-in exceptions can't have weak references."""


async def cancel(call: Coroutine[Any, Any, object]) -> None:
    """Cancel a call that has begun."""
    task = asyncio.ensure_future(call)
    await asyncio.sleep(0.05)
    task.cancel()
    await task


def test_the_garbage_collector_sees_a_call(waiting: ModuleType) -> None:
    class Holder:
        held: object = None

    holder = Holder()
    holder.held = waiting.numbers(holder)
    gone = weakref.ref(holder)
    del holder
    gc.collect()
    assert gone() is None


def test_a_call_that_finds_no_place_for_its_values_fails(sink: ModuleType, waiting: ModuleType) -> None:
    boxes = sink.misuse.fill_boxes()
    message = "^too many values are shared with Python at once$"
    try:
        with pytest.raises(RuntimeError, match=message):
            run(waiting.nap(1))
        with pytest.raises(RuntimeError, match=message):
            waiting.numbers(1)
    finally:
        sink.misuse.empty_boxes(boxes)
    assert run(waiting.nap(1)) == "you"


def test_only_an_asynchronous_call_can_use_what_it_has(misuse: ModuleType) -> None:
    assert misuse.wait_for_nothing() == 0


def test_a_call_that_runs_out_of_memory_raises_memory_error(sink: ModuleType, waiting: ModuleType) -> None:
    numbers = range(16)
    first = waiting.many(*numbers, None)
    job = inspect.getcoroutinelocals(first)["job"]

    calls: list[Callable[[], object]] = [
        lambda: waiting.many(*numbers, None).close(),
        partial(job.feed, 2**40),
        partial(attempt_but_memory, job.run),
    ]
    failures = [sum(fails_without_memory(call, allocation) for allocation in range(60)) for call in calls]
    first.close()
    assert all(failures)


def test_a_first_call_that_fails_can_be_tried_again(
    extensions: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Only a library that wasn't loaded before has a first call.
    shutil.copy(extensions / "kitchen_sink.abi3.so", tmp_path)
    module = fresh(tmp_path, "kitchen_sink")
    importlib.import_module("_imp").exec_dynamic(module)
    for allocation in range(6):  # after these, Python 3.11's compiler can fail without an exception
        assert fails_without_memory(lambda: module.waiting.nap(1), allocation)
    with monkeypatch.context() as patch, pytest.raises(ImportError):
        patch.setitem(sys.modules, "asyncio", None)
        module.waiting.nap(1)
    with monkeypatch.context() as patch, pytest.raises(TypeError):
        patch.setattr("concurrent.futures.ThreadPoolExecutor", None)
        module.waiting.nap(1)
    assert run(module.waiting.nap(1)) == "you"
