"""Checks of the memory that calls into an extension use."""

import gc
import importlib
import resource
import sys
import threading
import tracemalloc
from collections.abc import Callable, Sequence
from typing import Any


def attempt(function: Callable[..., object], *arguments: object) -> None:
    """Call a function that may fail in any way."""
    try:
        function(*arguments)
    except BaseException as error:  # the calls under test fail in every way there is
        assert not isinstance(error, KeyboardInterrupt)


def attempt_but_memory(function: Callable[..., object], *arguments: object) -> None:
    """Call a function that may fail in any way, and let only MemoryError through."""
    try:
        function(*arguments)
    except MemoryError:
        raise
    except Exception:
        return


def fails_without_memory(run: Callable[[], object], allocation: int) -> bool:
    """Run something with one allocation failing, counted from its start. Returns whether it raised MemoryError."""
    testcapi: Any = importlib.import_module("_testcapi")
    gc.disable()  # so that only this runs without memory, and not coverage, which would crash
    trace = sys.gettrace()
    sys.settrace(None)
    # Python uses the memory of small objects again without asking for it, so leave it none of those.
    held = [[2**40 + i, 2**20 + i, (i, i), [i], {i: i}] for i in range(300)]
    testcapi.set_nomemory(allocation, allocation + 1)
    try:
        run()
    except MemoryError:
        return True
    finally:
        testcapi.remove_mem_hooks()
        sys.settrace(trace)
        gc.enable()
        del held
    return False


def check_that_nothing_is_kept(run: Callable[[int], None], values: Sequence[object]) -> None:
    """Run something many times, and check that memory and the values' reference counts stay the same."""
    trace = threading.gettrace()
    threading.settrace(None)  # since coverage keeps some memory for every thread that it traces
    run(100)
    gc.collect()
    before = [sys.getrefcount(value) for value in values]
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
    threading.settrace(trace)
    assert [sys.getrefcount(value) for value in values] == before
    assert abs(sys.getrefcount(None) - nones) < 1_000  # not exact, as everything uses it
    assert grown < 10_000
    unit = 1 if sys.platform == "darwin" else 1024
    assert (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak) * unit < 50_000_000
