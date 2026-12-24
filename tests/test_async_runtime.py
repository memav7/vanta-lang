import asyncio
import unittest

from vanta.async_runtime import AsyncTaskScope, ByteChannel, ChannelClosed


class AsyncRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_scope_bounds_and_join(self):
        active = peak = 0
        done = []

        async def work(ctx, n):
            nonlocal active, peak
            self.assertEqual(ctx.request_id, "demo")
            self.assertGreater(ctx.remaining(), 0)
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(.001)
                done.append(n)
                return n * n
            finally:
                active -= 1

        async with AsyncTaskScope("demo", timeout=2, workers=2, max_tasks=6) as scope:
            tasks = [scope.submit(work, i) for i in range(6)]
            with self.assertRaisesRegex(RuntimeError, "submission limit"):
                scope.submit(work, 7)
        self.assertEqual([task.result() for task in tasks], [n * n for n in range(6)])
        self.assertEqual(set(done), set(range(6)))
        self.assertEqual(peak, 2)
        self.assertEqual(active, 0)
        with self.assertRaises(RuntimeError):
            scope.submit(work, 0)
        with self.assertRaises(RuntimeError):
            async with scope:
                pass

    async def test_sibling_failure_cancels_and_joins(self):
        started = asyncio.Event()
        cleaned = asyncio.Event()

        async def sibling(ctx):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cleaned.set()

        async def fail(ctx):
            await started.wait()
            raise ValueError("test failure")

        with self.assertRaises(ExceptionGroup) as error:
            async with AsyncTaskScope("fail", timeout=2, workers=2) as scope:
                child = scope.submit(sibling)
                scope.submit(fail)
        self.assertTrue(any(isinstance(e, ValueError) for e in error.exception.exceptions))
        self.assertTrue(cleaned.is_set())
        self.assertTrue(child.cancelled())

    async def test_deadline_and_explicit_cancel(self):
        cleaned = asyncio.Event()

        async def stopped(ctx):
            try:
                await asyncio.sleep(10)
            finally:
                cleaned.set()

        with self.assertRaises(TimeoutError):
            async with AsyncTaskScope("deadline", timeout=.05, workers=1) as scope:
                job = scope.submit(stopped)
        self.assertTrue(job.cancelled())
        self.assertTrue(cleaned.is_set())
        async with AsyncTaskScope("cancel", timeout=2) as scope:
            job = scope.submit(stopped)
            scope.cancel()
            with self.assertRaises(RuntimeError):
                scope.submit(stopped)
        self.assertTrue(job.cancelled())

    async def test_channel_backpressure_close(self):
        channel = ByteChannel(max_bytes=4, max_chunks=2)
        await channel.send(b"ab")
        await channel.send(b"cd")
        blocked = asyncio.create_task(channel.send(b"ef"))
        await asyncio.sleep(0)
        self.assertFalse(blocked.done())
        self.assertEqual(await channel.receive(), b"ab")
        await asyncio.wait_for(blocked, 1)
        await channel.close()
        self.assertEqual(await channel.receive(), b"cd")
        self.assertEqual(await channel.receive(), b"ef")
        self.assertIsNone(await channel.receive())
        with self.assertRaises(ChannelClosed):
            await channel.send(b"x")

    async def test_channel_abort_wakes_waiters_and_discards(self):
        channel = ByteChannel(max_bytes=1, max_chunks=1)
        await channel.send(b"a")
        blocked = asyncio.create_task(channel.send(b"b"))
        await asyncio.sleep(0)
        await channel.abort()
        with self.assertRaises(ChannelClosed):
            await asyncio.wait_for(blocked, 1)
        with self.assertRaises(ChannelClosed):
            await channel.receive()
        empty = ByteChannel()
        receiving = asyncio.create_task(empty.receive())
        await asyncio.sleep(0)
        await empty.close()
        self.assertIsNone(await asyncio.wait_for(receiving, 1))

    async def test_cancelled_send_not_enqueued_and_policy(self):
        channel = ByteChannel(max_bytes=1, max_chunks=1)
        await channel.send(b"a")
        blocked = asyncio.create_task(channel.send(b"b"))
        await asyncio.sleep(0)
        blocked.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await blocked
        self.assertEqual(await channel.receive(), b"a")
        await channel.close()
        self.assertIsNone(await channel.receive())
        for invalid in (b"", b"ab", bytearray(b"x")):
            with self.assertRaises(ValueError):
                await channel.send(invalid)
        for timeout in (float("nan"), float("inf"), True, 0):
            with self.assertRaises(ValueError):
                AsyncTaskScope("demo", timeout=timeout)

    async def test_scope_owner(self):
        async def callback(ctx):
            pass
        async def child(scope):
            with self.assertRaises(RuntimeError):
                scope.submit(callback)
        async with AsyncTaskScope("owner", timeout=2) as scope:
            await asyncio.create_task(child(scope))
