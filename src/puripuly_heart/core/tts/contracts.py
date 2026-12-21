
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class TTSRequest:
    text: str
    language: str
    voice: str = "male"


@dataclass(frozen=True, slots=True)
class TTSResult:
    audio: bytes
    audio_format: str
    sample_rate: int | None = None


class TTSProvider(Protocol):
    async def synthesize(
        self,
        request: TTSRequest,
    ) -> TTSResult:
        ...
