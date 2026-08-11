"""Bounded reads of uploaded files (§7.10a).

``UploadFile.read()`` returns however many bytes were sent. Starlette spools
past a few megabytes to a temp file, so a single large upload does not exhaust
memory on arrival — but the ingest pipeline then holds the whole thing, parses
it, and chunks it, and nothing in between said no. The cap is applied where the
bytes are first taken, so an oversized file is refused before any of that runs.
"""

from __future__ import annotations

from fastapi import HTTPException, UploadFile, status

#: Largest accepted upload. Comfortably above the largest ordinance PDF in the
#: corpus, and well below what parsing one of these can cost in memory.
MAX_UPLOAD_BYTES = 64 * 1024 * 1024

_CHUNK = 1024 * 1024


class UploadTooLarge(Exception):
    """Raised when an upload exceeds :data:`MAX_UPLOAD_BYTES`."""

    def __init__(self, filename: str, limit: int) -> None:
        readable = f"{limit // (1024 * 1024)} MB" if limit >= 1024 * 1024 else f"{limit} bytes"
        super().__init__(f"{filename} is larger than the {readable} upload limit")
        self.filename = filename
        self.limit = limit


def read_upload(upload: UploadFile, *, limit: int | None = None) -> bytes:
    """Read ``upload`` fully, or raise :class:`UploadTooLarge`.

    Read in chunks and stop at the limit rather than reading everything and
    measuring afterwards: measuring afterwards means the oversized file was
    already in memory, which is the thing being prevented.
    """
    limit = MAX_UPLOAD_BYTES if limit is None else limit
    name = upload.filename or "unnamed"
    parts: list[bytes] = []
    total = 0
    while True:
        chunk = upload.file.read(_CHUNK)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise UploadTooLarge(name, limit)
        parts.append(chunk)
    return b"".join(parts)


def read_upload_or_413(upload: UploadFile, *, limit: int | None = None) -> bytes:
    """:func:`read_upload`, with the size refusal as HTTP 413."""
    try:
        return read_upload(upload, limit=limit)
    except UploadTooLarge as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
