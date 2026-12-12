"""Start the upstream editor and bridge its private loopback to one Unix socket."""

import asyncio
import os
import signal
import sys
from contextlib import suppress
from pathlib import Path

SOCKET = Path("/bridge/editor.sock")
EDITOR_COMMAND = (
    "/app/.venv/bin/python",
    "-m",
    "editor_gui.main",
    "--web=127.0.0.1:8080",
    "--web-no-browser",
    "--web-files=/projects",
    "--web-trust-proxy",
    "--web-proxy-ip=127.0.0.1",
    "--no-connect",
    "--no-bus-writes",
)


async def pipe(source: asyncio.StreamReader, destination: asyncio.StreamWriter):
    while chunk := await source.read(64 * 1024):
        destination.write(chunk)
        await destination.drain()
    destination.write_eof()


async def bridge(client: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
    try:
        upstream, upstream_writer = await asyncio.open_connection("127.0.0.1", 8080)
        directions = [
            asyncio.create_task(pipe(client, upstream_writer)),
            asyncio.create_task(pipe(upstream, client_writer)),
        ]
        try:
            await asyncio.gather(*directions)
        finally:
            for direction in directions:
                direction.cancel()
            await asyncio.gather(*directions, return_exceptions=True)
            upstream_writer.close()
    except OSError:
        pass
    finally:
        client_writer.close()


async def run() -> int:
    if sys.platform == "win32":
        raise RuntimeError("The editor container bridge requires a Linux Unix socket")
    os.umask(0o077)
    SOCKET.unlink(missing_ok=True)
    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(signum, stopping.set)
    async with await asyncio.start_unix_server(bridge, path=SOCKET):
        child = await asyncio.create_subprocess_exec(*EDITOR_COMMAND)
        exited = asyncio.create_task(child.wait())
        stop = asyncio.create_task(stopping.wait())
        try:
            await asyncio.wait((exited, stop), return_when=asyncio.FIRST_COMPLETED)
            if not exited.done():
                with suppress(ProcessLookupError):
                    child.terminate()
            code = await exited
            return 0 if stopping.is_set() else code
        finally:
            stop.cancel()
            SOCKET.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
