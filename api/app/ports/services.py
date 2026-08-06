"""The remaining ports (§4.4). Protocols only — core owns these interfaces."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from app.core.models import ParsedDocument
from app.ports.retriever import Candidate


@runtime_checkable
class EmbeddingPort(Protocol):
    model: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


@runtime_checkable
class ChatPort(Protocol):
    model: str

    def complete(
        self,
        system: str,
        user: str,
        *,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.0,
    ) -> str: ...


@runtime_checkable
class RerankerPort(Protocol):
    name: str

    def rank(self, query: str, candidates: list[Candidate], top_k: int) -> list[Candidate]: ...


@runtime_checkable
class ClockPort(Protocol):
    """Mandatory injection (§4.4).

    `core` must never call `date.today()`. Without this the temporal feature —
    the thing most likely to be wrong in production — is untestable except by
    waiting for the calendar.
    """

    def today(self) -> date: ...
    def now(self) -> datetime: ...


@runtime_checkable
class DocumentParserPort(Protocol):
    name: str
    extensions: tuple[str, ...]

    def parse(self, path: str | Path) -> ParsedDocument: ...
