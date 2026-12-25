"""Common contract for one streaming translation session."""
from __future__ import annotations

from dataclasses import dataclass
from typing import AsyncIterator, Protocol

from doppelvoice.engine.usage import TokenUsage


@dataclass(frozen=True)
class TranslationEvent:
    """Audio follows the session format; usage is an increment, never a running total."""
    kind: str
    audio: bytes | None = None
    text: str | None = None
    raw_event: int | None = None
    status_code: int | None = None
    message: str | None = None
    is_definite: bool = False
    usage: TokenUsage | None = None


class TranslationClient(Protocol):
    async def connect(self) -> None: ...
    async def start_session(self) -> None: ...
    async def send_audio(self, pcm_bytes: bytes) -> None: ...
    def iter_events(self) -> AsyncIterator[TranslationEvent]: ...
    async def finish_session(self) -> None: ...
    async def close(self) -> None: ...
