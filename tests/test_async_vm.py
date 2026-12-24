import asyncio
import os
import platform
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from vanta.async_runtime import AsyncTaskScope
from vanta.async_vm import run_isolated_async
from vanta.bytecode import compile_source
from vanta.isolation import FailureCode, IsolatedFailure

VM = Path(__file__).resolve().parents[1] / "runtime/build/vvm"
STRICT = sys.platform.startswith("linux") and sys.byteorder == "little" and platform.machine().lower() in ("x86_64", "aarch64")


@unittest.skipUnless(os.name == "posix" and VM.is_file(), "native POSIX VM required")
class AsyncNativeVM(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_native_invocations(self):
        async def run(ctx, n):
            artifact = compile_source(f"fn main(){{print({n}*{n});}}").encode()
            return (await run_isolated_async(artifact, strict=STRICT, timeout=2)).stdout
        async with AsyncTaskScope("native", timeout=4, workers=2, max_tasks=4) as scope:
            jobs = [scope.submit(run, n) for n in range(4)]
        self.assertEqual([j.result() for j in jobs], ["0\n", "1\n", "4\n", "9\n"])

    async def test_malformed_output_limit_and_deadline(self):
        for code, kwargs, expected in (
            (b"bad bytecode", {}, FailureCode.REJECTED),
            (compile_source('fn main(){while true {print(1234567);}}').encode(),
             {"output_bytes": 100}, FailureCode.OUTPUT_LIMIT),
            (compile_source('fn main(){while true {}}').encode(),
             {"steps": 100_000_000, "timeout": .05}, FailureCode.TIMEOUT),
        ):
            with self.subTest(expected=expected):
                with self.assertRaises(IsolatedFailure) as error:
                    await run_isolated_async(code, strict=STRICT, **kwargs)
                self.assertEqual(error.exception.code, expected)

    async def test_cancellation_during_launch_reaps(self):
        actual = asyncio.create_subprocess_exec
        started, release = asyncio.Event(), asyncio.Event()
        processes = []

        async def delayed(*args, **kwargs):
            proc = await actual(*args, **kwargs)
            processes.append(proc)
            started.set()
            await release.wait()
            return proc

        artifact = compile_source('fn main(){while true {}}').encode()
        with patch("vanta.async_vm.asyncio.create_subprocess_exec", side_effect=delayed):
            job = asyncio.create_task(run_isolated_async(artifact, strict=STRICT, timeout=4,
                                                         steps=100_000_000))
            await asyncio.wait_for(started.wait(), 2)
            job.cancel()
            await asyncio.sleep(0)
            job.cancel()
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(job, 3)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].returncode)

    async def test_default_policy(self):
        artifact = compile_source('fn main(){print(42);}').encode()
        if STRICT:
            self.assertEqual((await run_isolated_async(artifact)).stdout, "42\n")
        else:
            with self.assertRaises(IsolatedFailure) as error:
                await run_isolated_async(artifact)
            self.assertEqual(error.exception.code, FailureCode.POLICY_UNAVAILABLE)
