"""An answer to a request whose body is still arriving (ADR-0027).

Closing the connection while the client is sending resets it, and most clients then never see the
answer. So the whole answer is sent first and what still arrives is thrown away, for a limited
time; then the connection is closed. Web servers call this a lingering close.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator
from typing import Final

from fastapi import Request, Response
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive, Scope, Send

LINGER_SECONDS: Final = 30.0  # in all
IDLE_SECONDS: Final = 3.0  # without a byte: the client has read the answer and waits
_READ = "kpitree_body_read"


async def body_of(request: Request) -> AsyncIterator[bytes]:
    """The body in pieces; remembers in the request whether its end was read.

    Raises:
        ClientDisconnect: if the client goes away before the end.
    """
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            request.scope[_READ] = True
            raise ClientDisconnect
        last = not message.get("more_body", False)
        if last:
            request.scope[_READ] = True
        if chunk := message.get("body", b""):
            yield chunk
        if last:
            return


class AnswerBeforeBody(Response):
    """Sends ``answer``, then discards the rest of the request body."""

    def __init__(self, answer: Response) -> None:
        self.answer = answer
        self.background = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get(_READ):
            await self.answer(scope, receive, send)
            return
        self.answer.headers["Connection"] = "close"

        async def hold(message: Message) -> None:
            if message["type"] == "http.response.body":
                message = {**message, "more_body": True}
            await send(message)

        await self.answer(scope, receive, hold)
        await _discard(receive)
        await send({"type": "http.response.body", "body": b"", "more_body": False})


async def _discard(receive: Receive) -> None:
    end = time.monotonic() + LINGER_SECONDS
    while (left := end - time.monotonic()) > 0:
        try:
            message = await asyncio.wait_for(receive(), min(left, IDLE_SECONDS))
        except TimeoutError:
            return
        if message["type"] == "http.disconnect" or not message.get("more_body", False):
            return
