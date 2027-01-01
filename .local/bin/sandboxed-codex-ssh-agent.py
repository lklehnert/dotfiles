#!/usr/bin/env python3
"""Forward a Lubox-local SSH agent through a private, shared UNIX socket."""

import asyncio
import os
import sys


async def copy_stream(reader, writer):
    while data := await reader.read(64 * 1024):
        writer.write(data)
        await writer.drain()
    writer.write_eof()


async def serve(agent_socket, proxy_socket):
    async def forward(client_reader, client_writer):
        agent_writer = None
        try:
            agent_reader, agent_writer = await asyncio.open_unix_connection(agent_socket)
            await asyncio.gather(
                copy_stream(client_reader, agent_writer),
                copy_stream(agent_reader, client_writer),
            )
        except OSError:
            pass
        finally:
            if agent_writer is not None:
                agent_writer.close()
            client_writer.close()

    os.umask(0o077)
    async with await asyncio.start_unix_server(forward, path=proxy_socket) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve(*sys.argv[1:]))
