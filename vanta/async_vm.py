"""Async supervision of isolated native guest processes, not guest async syntax.

Bound parallel process counts with AsyncTaskScope and external cgroups.
Startup and cleanup are shielded so cancellation cannot abandon a child.
"""
import asyncio
import os
from pathlib import Path
import signal
import sys
import tempfile

from .isolation import FailureCode, IsolatedFailure, _validate_launch, _isolated_result


async def _finish(task):
    """Wait for owned cleanup even when the parent is cancelled repeatedly."""
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():
                raise
    return task.result()


async def _kill_reap(proc):
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    await proc.wait()


async def run_isolated_async(bytecode: bytes, *, executable=None, timeout: float = 2,
                             steps: int = 1_000_000, allocation_mib: int = 64,
                             process_mib: int = 256, output_bytes: int = 1_000_000,
                             strict: bool = True):
    """Execute bytecode; cancel/expire kills and reaps the owned process.

    OS startup/reaping may delay cleanup. VM path is trusted operator config.
    """
    vm, launcher = _validate_launch(bytecode, executable, timeout, steps,
                                    allocation_mib, process_mib, output_bytes, strict)
    deadline = asyncio.get_running_loop().time() + timeout
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"}
    with tempfile.TemporaryDirectory(prefix="vanta-async-") as tmp:
        root = Path(tmp)
        artifact = root / "program.vbc"
        artifact.write_bytes(bytecode)
        with (root / "stdout").open("w+b") as stdout, (root / "stderr").open("w+b") as stderr:
            args = [sys.executable, "-I", str(launcher), str(vm), str(artifact), str(timeout),
                    str(steps), str(allocation_mib), str(process_mib), str(output_bytes),
                    "strict" if strict else "trusted"]
            launch = asyncio.create_task(asyncio.create_subprocess_exec(
                *args, stdin=asyncio.subprocess.DEVNULL, stdout=stdout, stderr=stderr,
                env=env, cwd=root, start_new_session=True, close_fds=True))
            proc = None
            try:
                async with asyncio.timeout_at(deadline):
                    proc = await asyncio.shield(launch)
                    status = await proc.wait()
            except (TimeoutError, asyncio.CancelledError) as error:
                if proc is None:
                    try:
                        proc = await _finish(launch)
                    except OSError:
                        pass
                if proc is not None:
                    await _finish(asyncio.create_task(_kill_reap(proc)))
                if isinstance(error, TimeoutError):
                    raise IsolatedFailure(FailureCode.TIMEOUT) from None
                raise
            except OSError:
                if proc is not None:
                    await _finish(asyncio.create_task(_kill_reap(proc)))
                raise IsolatedFailure(FailureCode.LAUNCH_FAILED) from None
            except BaseException:
                if proc is not None:
                    await _finish(asyncio.create_task(_kill_reap(proc)))
                raise
            return _isolated_result(status, stdout, output_bytes, strict)
