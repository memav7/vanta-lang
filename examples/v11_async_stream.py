"""Run from the repository root: python3 -m examples.v11_async_stream."""
import asyncio

from vanta.async_runtime import AsyncTaskScope, ByteChannel


async def main():
    channel = ByteChannel(max_bytes=8, max_chunks=2)

    async def produce(ctx):
        try:
            for chunk in (b"one", b"two", b"three"):
                ctx.checkpoint()
                await channel.send(chunk)
        finally:
            await channel.close()

    async def consume(ctx):
        result = []
        while (chunk := await channel.receive()) is not None:
            ctx.checkpoint()
            result.append(chunk.decode("ascii"))
        return result

    async with AsyncTaskScope("synthetic-stream", timeout=2, workers=2) as scope:
        scope.submit(produce)
        received = scope.submit(consume)
    print(received.result())


if __name__ == "__main__":
    asyncio.run(main())
