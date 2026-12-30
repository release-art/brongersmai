"""Runs Blood's asynchronous functions on threads, for asyncio.

The build puts this source in every extension that has such functions, where `shim.c` runs it. So it uses only the
standard library.
"""

import asyncio
from collections.abc import AsyncGenerator, AsyncIterable, Callable, Coroutine
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Protocol


class Job(Protocol):
    """A call with its arguments, made by `shim.c`. Only `run`, `pull` and `feed` can wait, with the GIL released."""

    def run(self) -> object:
        """Run the Blood function, or do nothing if the call was cancelled before."""
        ...

    def cancel(self) -> bool:
        """Tell the function to stop, and take no more values from it. Returns whether it ever began."""
        ...

    def pull(self) -> list[object] | None:
        """The next values that the function made, or `None` at the end."""
        ...

    def has_room(self) -> bool:
        """Whether `feed` would return at once."""
        ...

    def feed(self, value: object) -> bool:
        """Give the function a value. Returns whether it can still take more."""
        ...

    def finish(self) -> None:
        """Tell the function that there are no more values for it."""
        ...


def _outcome(run: Callable[[], object]) -> tuple[object, BaseException | None]:
    """Run a function. A future can't have a `StopIteration`, and complains about an error that nobody asks for."""
    try:
        return run(), None
    except BaseException as error:  # it is raised where the call is awaited
        return None, error


async def _settle(*futures: asyncio.Future[Any]) -> None:
    """Wait until all of these are done, even if this task is cancelled meanwhile."""
    cancelled = None
    while pending := [future for future in futures if not future.done()]:
        try:
            await asyncio.wait(pending)
        except asyncio.CancelledError as error:
            cancelled = error
    if cancelled:
        raise cancelled


class _Call:
    """A call on its way, and the task that feeds it if it has an input stream."""

    def __init__(self, job: Job, pool: ThreadPoolExecutor | None, *stream: AsyncIterable[object]) -> None:
        self._loop = asyncio.get_running_loop()
        self._job = job
        self._pool = pool
        self._work = self._loop.run_in_executor(pool, _outcome, job.run)
        self._feeders = [self._loop.create_task(self._feed(each)) for each in stream]

    async def _feed(self, stream: AsyncIterable[object]) -> None:
        try:
            async for value in stream:
                if self._job.has_room():
                    wanted = self._job.feed(value)
                else:
                    wanted = await self._loop.run_in_executor(self._pool, self._job.feed, value)
                if not wanted:
                    return
            self._job.finish()
        except BaseException:
            # Not `finish`, or this would look like the end of the stream.
            self._job.cancel()
            raise

    async def pull(self) -> list[object] | None:
        return await self._loop.run_in_executor(self._pool, self._job.pull)

    async def result(self) -> object:
        await asyncio.wait([self._work])
        for feeder in self._feeders:
            unfinished = feeder.cancel()
            await asyncio.wait([feeder])
            # Whatever the function made of a stream that broke, it didn't have all of it.
            if not (unfinished and feeder.cancelled()):
                feeder.result()
        value, error = self._work.result()
        try:
            if error:
                raise error
            return value
        finally:
            del error  # its traceback refers to this frame

    async def stop(self) -> None:
        """Leave no thread and no task behind."""
        for feeder in self._feeders:
            feeder.cancel()
        if self._job.cancel():
            await _settle(self._work, *self._feeders)
        else:  # it never will begin, and may wait for a thread for long
            await _settle(*self._feeders)


class Driver:
    """Starts the calls of one extension, on `threads` of its own, or on asyncio's if that is 0."""

    def __init__(self, threads: int) -> None:
        self._pool = ThreadPoolExecutor(threads) if threads else None

    def __call__(
        self, job: Job, name: str, streams: bool, *stream: AsyncIterable[object]
    ) -> Coroutine[Any, Any, object] | AsyncGenerator[object, None]:
        """Make the coroutine or the asynchronous generator that runs a call."""
        made: Any = self._stream(job, *stream) if streams else self._call(job, *stream)
        made.__name__ = made.__qualname__ = name
        return made

    async def _call(self, job: Job, *stream: AsyncIterable[object]) -> object:
        # A call that waits for Python must not take the threads that Python may need to go on.
        own = ThreadPoolExecutor(2) if stream else None
        call = _Call(job, own or self._pool, *stream)
        try:
            return await call.result()
        finally:
            await call.stop()
            if own:
                own.shutdown(wait=False)

    async def _stream(self, job: Job, *stream: AsyncIterable[object]) -> AsyncGenerator[object, None]:
        own = ThreadPoolExecutor(3)
        call = _Call(job, own, *stream)
        try:
            while (values := await call.pull()) is not None:
                for value in values:
                    yield value
            await call.result()
        finally:
            await call.stop()
            own.shutdown(wait=False)
