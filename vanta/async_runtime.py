"""Bounded structured concurrency and byte-stream backpressure for trusted hosts.

No guest callbacks, hidden threads or permission grants. Blocking or cancellation-
resistant code is outside this contract; use an isolated process for hard limits.
"""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Awaitable, Callable, TypeVar

T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class AsyncContext:
    request_id: str
    deadline: float

    def remaining(self) -> float:
        return max(0.0, self.deadline - asyncio.get_running_loop().time())

    def checkpoint(self) -> None:
        if self.remaining() == 0:
            raise TimeoutError("Vanta scope deadline exceeded")


class AsyncTaskScope:
    """Single-owner TaskGroup with bounded concurrency and total submissions.

    Submit coroutine factories, not pre-created coroutines. Exiting joins all
    accepted children; sibling failure or expiry requests cancellation. The
    deadline is shared, not reset for each queued child. Python ExceptionGroup
    errors stay in the trusted host. Cancellation remains cooperative.
    """

    def __init__(self, request_id: str, *, timeout: float, workers: int = 8,
                 max_tasks: int = 128):
        if type(request_id) is not str or not 1 <= len(request_id) <= 128:
            raise ValueError("request ID policy")
        if type(timeout) not in (int, float) or not 0 < timeout <= 60:
            raise ValueError("timeout policy")
        if type(workers) is not int or type(max_tasks) is not int or not 1 <= workers <= max_tasks <= 1024 or workers > 64:
            raise ValueError("task scope policy")
        self._id, self._timeout = request_id, timeout
        self._workers, self._max_tasks = workers, max_tasks
        self._stack = AsyncExitStack()
        self._owner = None
        self._state = "new"
        self._tasks: list[asyncio.Task] = []

    async def __aenter__(self) -> AsyncTaskScope:
        if self._state != "new":
            raise RuntimeError("task scope is single-use")
        self._owner = asyncio.current_task()
        if self._owner is None:
            raise RuntimeError("task scope requires an asyncio task")
        self._state = "active"
        self.context = AsyncContext(self._id, asyncio.get_running_loop().time() + self._timeout)
        self._slots = asyncio.Semaphore(self._workers)
        try:
            await self._stack.enter_async_context(asyncio.timeout_at(self.context.deadline))
            self._group = await self._stack.enter_async_context(asyncio.TaskGroup())
        except BaseException:
            self._state = "closed"
            await self._stack.aclose()
            raise
        return self

    def _check_owner(self) -> None:
        if self._state != "active" or asyncio.current_task() is not self._owner:
            raise RuntimeError("scope closed or not owned by current task")

    def submit(self, fn: Callable[..., Awaitable[T]], *args) -> asyncio.Task[T]:
        self._check_owner()
        self.context.checkpoint()
        if not callable(fn) or len(self._tasks) >= self._max_tasks:
            raise RuntimeError("invalid factory or submission limit exceeded")

        async def invoke() -> T:
            async with self._slots:
                self.context.checkpoint()
                result = await fn(self.context, *args)
                self.context.checkpoint()
                return result

        coro = invoke()
        try:
            task = self._group.create_task(coro)
        except BaseException:
            coro.close()
            raise
        self._tasks.append(task)
        return task

    def cancel(self) -> None:
        self._check_owner()
        self._state = "cancelling"
        for task in self._tasks:
            task.cancel()

    async def __aexit__(self, typ, value, traceback):
        if asyncio.current_task() is not self._owner or self._state not in ("active", "cancelling"):
            raise RuntimeError("invalid task scope exit")
        self._state = "closing"
        try:
            return await self._stack.__aexit__(typ, value, traceback)
        finally:
            self._state = "closed"


class ChannelClosed(RuntimeError):
    pass


class ByteChannel:
    """FIFO immutable byte chunks, bounded by bytes and count, one event loop.

    send waits for space; receive waits for data and returns None at graceful
    EOF. close preserves accepted bytes; abort discards them and wakes waiters.
    This is transport backpressure, *not* encryption, authentication or an RSS
    guarantee. Callers may retain their own copies; bound producers via scopes.
    """

    def __init__(self, *, max_bytes: int = 1024 * 1024, max_chunks: int = 64):
        if type(max_bytes) is not int or not 1 <= max_bytes <= 64 * 1024 * 1024:
            raise ValueError("channel byte limit")
        if type(max_chunks) is not int or not 1 <= max_chunks <= 1024:
            raise ValueError("channel chunk limit")
        self._max_bytes, self._max_chunks = max_bytes, max_chunks
        self._items: deque[bytes] = deque()
        self._bytes = 0
        self._state = "open"
        self._changed = asyncio.Condition()
        self._loop = None

    def _check_loop(self) -> None:
        loop = asyncio.get_running_loop()
        if self._loop is None:
            self._loop = loop
        elif self._loop is not loop:
            raise RuntimeError("channel belongs to another event loop")

    async def send(self, data: bytes) -> None:
        self._check_loop()
        if type(data) is not bytes or not 1 <= len(data) <= self._max_bytes:
            raise ValueError("expected nonempty bounded immutable bytes")
        async with self._changed:
            await self._changed.wait_for(lambda: self._state != "open" or (
                len(self._items) < self._max_chunks and self._bytes + len(data) <= self._max_bytes))
            if self._state != "open":
                raise ChannelClosed("channel is closed")
            self._items.append(data)
            self._bytes += len(data)
            self._changed.notify_all()

    async def receive(self) -> bytes | None:
        self._check_loop()
        async with self._changed:
            await self._changed.wait_for(lambda: self._items or self._state != "open")
            if self._state == "aborted":
                raise ChannelClosed("channel aborted")
            if not self._items:
                return None
            data = self._items.popleft()
            self._bytes -= len(data)
            self._changed.notify_all()
            return data

    async def close(self) -> None:
        self._check_loop()
        async with self._changed:
            if self._state == "open":
                self._state = "closed"
                self._changed.notify_all()

    async def abort(self) -> None:
        self._check_loop()
        async with self._changed:
            self._state = "aborted"
            self._items.clear()
            self._bytes = 0
            self._changed.notify_all()
