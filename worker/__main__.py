"""``python -m worker``: run until SIGTERM or SIGINT, then hand unfinished tickets back to the queue."""

import asyncio
import signal

from worker.app import serve


async def _main() -> None:
    """Stop cleanly on either signal."""
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    await serve(stop)


if __name__ == "__main__":
    asyncio.run(_main())
