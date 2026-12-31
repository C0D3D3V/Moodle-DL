"""A server that decides about each connection, for example to close it without an answer."""

import asyncio
import contextlib


class RawServer:
    "Answers each request as answer() decides, and counts the connections."

    def __init__(self, answer):
        self.answer = answer
        self.connections = 0
        self.open_connections = 0
        self.most_open_connections = 0
        self.requests = []
        self._handlers = []

    @contextlib.asynccontextmanager
    async def run(self):
        async with await asyncio.start_server(self._handle, '127.0.0.1', 0) as server:
            self.port = server.sockets[0].getsockname()[1]
            self.url = f'http://127.0.0.1:{self.port}/'
            try:
                yield self
            finally:
                for handler in self._handlers:
                    handler.cancel()

    async def _handle(self, reader, writer):
        self._handlers.append(asyncio.current_task())
        self.connections += 1
        self.open_connections += 1
        self.most_open_connections = max(self.most_open_connections, self.open_connections)
        try:
            number = 0
            while True:
                head = (await reader.readuntil(b'\r\n\r\n')).decode()
                length = next((int(line[15:]) for line in head.split('\r\n') if line.startswith('Content-Length:')), 0)
                self.requests.append(head + (await reader.readexactly(length)).decode())
                number += 1
                answer = await self.answer(self, self.connections, number)
                if answer is None:
                    return
                writer.write(answer)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self.open_connections -= 1
            writer.close()
