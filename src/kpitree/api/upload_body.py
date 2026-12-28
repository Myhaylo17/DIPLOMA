"""One uploaded file from a request body to disk, without holding it in memory (ADR-0026).

Starlette's own ``request.form()`` reads a body of any size into the system's temporary directory
before a route sees it. Here the size is checked first from the header, then again while the body
streams, and the only copy goes to the directory of the upload.
"""

from __future__ import annotations

import asyncio
import unicodedata
from collections.abc import AsyncGenerator
from pathlib import Path

from fastapi import Request
from starlette.datastructures import Headers, UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from kpitree.api.early_answer import body_of
from kpitree.api.errors import ApiError

DISK_CHUNK = 2 * 1024 * 1024  # the body reaches the disk in pieces of this size
OVERHEAD = 64 * 1024  # boundaries and headers around the file
MAX_NAME = 120
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def too_large(max_bytes: int) -> ApiError:
    """413 ``file_too_large``."""
    return ApiError(
        413,
        "file_too_large",
        f"The file is larger than {max_bytes / 2**20:,.0f} MB. Keep only the columns and rows you "
        "need, or save it as .parquet or .csv.gz.",
        details={"max_bytes": max_bytes},
    )


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_upload", message)


def stated_length(headers: Headers) -> int | None:
    """The Content-Length header, or ``None`` when it is missing or not a number."""
    text = headers.get("content-length", "")
    return int(text[:20]) if text.isascii() and text.isdigit() else None


class _OneFileParser(MultiPartParser):
    """Accepts one file part, writes it to ``target`` and stops at the size limit."""

    def __init__(
        self, headers: Headers, stream: AsyncGenerator[bytes, None], target: Path, max_bytes: int
    ) -> None:
        super().__init__(headers, stream, max_files=1, max_fields=0)
        self._target = target
        self._max_bytes = max_bytes
        self._size = 0

    def on_headers_finished(self) -> None:
        super().on_headers_finished()
        part = self._current_part
        if part.file is not None:
            # The parent has opened a file in the system's temporary directory (still empty).
            self._files_to_close_on_error.pop().close()
            own = self._target.open("wb", buffering=DISK_CHUNK)
            self._files_to_close_on_error.append(own)  # type: ignore[arg-type]
            part.file = UploadFile(own, size=0, filename=part.file.filename)

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        self._size += end - start
        if self._size > self._max_bytes:
            raise too_large(self._max_bytes)
        super().on_part_data(data, start, end)


async def _counted(
    request: Request, max_bytes: int, idle: float, total: float
) -> AsyncGenerator[bytes, None]:
    """The body, stopped when it is longer than the limit (whatever Content-Length said) or when
    it does not come: a request that only waits would keep a place that others need."""
    size = 0
    body = body_of(request)
    clock = asyncio.get_running_loop().time
    end = clock() + total
    while True:
        try:
            async with asyncio.timeout_at(min(clock() + idle, end)):
                chunk = await anext(body, None)
        except TimeoutError as exc:
            raise ApiError(
                408, "upload_timeout", "The file did not arrive in time. Upload it again."
            ) from exc
        if chunk is None:
            return
        size += len(chunk)
        if size > max_bytes + OVERHEAD:
            raise too_large(max_bytes)
        yield chunk


def check_length(request: Request, max_bytes: int) -> None:
    """Refuse by the Content-Length header, before anything is read.

    Raises:
        ApiError: 413 ``file_too_large``.
    """
    length = stated_length(request.headers)
    if length is not None and length > max_bytes + OVERHEAD:
        raise too_large(max_bytes)


async def receive_file(
    request: Request, target: Path, max_bytes: int, *, idle: float, total: float
) -> tuple[str, int]:
    """Write the one file of a multipart request to ``target``; returns its name and size.

    The name is only for display (see :func:`shown_name`).

    Raises:
        ApiError: 413 ``file_too_large``, or 422 ``invalid_upload`` if the body is not a multipart
            form with exactly one part ``file``, or 408 ``upload_timeout`` if nothing came for
            ``idle`` seconds or not everything within ``total`` seconds.
    """
    kind = request.headers.get("content-type", "")
    if kind.partition(";")[0].strip().lower() != "multipart/form-data":
        raise _invalid("Send the file as a form (multipart/form-data) with one part named 'file'.")
    parser = _OneFileParser(
        request.headers, _counted(request, max_bytes, idle, total), target, max_bytes
    )
    try:
        form = await parser.parse()
    except MultiPartException as exc:
        raise _invalid("Send exactly one file, in a part named 'file', and nothing else.") from exc
    items = form.multi_items()
    try:
        if len(items) != 1 or items[0][0] != "file" or not isinstance(items[0][1], UploadFile):
            raise _invalid("Send exactly one file, in a part named 'file', and nothing else.")
        file = items[0][1]
        name = shown_name(file.filename or "")
        if not name:
            raise _invalid("The file has no name. Choose a file and send it again.")
        return name, file.size or 0
    finally:
        await form.close()


def shown_name(name: str) -> str:
    """The client's file name for display: no directories, no control characters, not too long.

    It is never used as a path.
    """
    base = unicodedata.normalize("NFC", name).replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if unicodedata.category(c) not in _HIDDEN)
    base = base.strip()
    if len(base) <= MAX_NAME:
        return base
    stem, dot, extension = base.rpartition(".")
    if not dot or len(extension) > 10:
        return base[:MAX_NAME]
    return f"{stem[: MAX_NAME - len(extension) - 2]}….{extension}"
