
from __future__ import annotations

import asyncio
import io
import wave
from datetime import datetime, timezone
from typing import Final

import httpx

from puripuly_heart.core.tts.contracts import TTSRequest, TTSResult


_MODEL_ID: Final[str] = "@cf/deepgram/aura-1"
_API_URL_TEMPLATE: Final[str] = (
    "https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model_id}"
)
_DEFAULT_DAILY_CHARACTER_LIMIT: Final[int] = 6_000


class CloudflareWorkersAITTSError(RuntimeError):
    """Raised when Cloudflare Workers AI cannot synthesize speech."""


class CloudflareWorkersAITTSProvider:
    """Cloudflare Workers AI Aura-1 adapter for English Zeus-voice TTS."""

    def __init__(
        self,
        *,
        account_id: str,
        api_token: str,
        timeout_seconds: float = 30.0,
        daily_character_limit: int = _DEFAULT_DAILY_CHARACTER_LIMIT,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        account_id = account_id.strip()
        api_token = api_token.strip()

        if not account_id:
            raise ValueError("Cloudflare account_id must not be empty")
        if not api_token:
            raise ValueError("Cloudflare API token must not be empty")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if daily_character_limit < 1:
            raise ValueError("daily_character_limit must be positive")

        self._account_id = account_id
        self._api_token = api_token
        self._timeout = httpx.Timeout(timeout_seconds)
        self._daily_character_limit = daily_character_limit
        self._transport = transport

        self._usage_day = datetime.now(timezone.utc).date()
        self._reserved_characters = 0
        self._usage_lock = asyncio.Lock()

    def __repr__(self) -> str:
        return (
            f"{type(self).__name__}(account_id={self._account_id!r}, "
            "api_token=<redacted>)"
        )

    async def synthesize(self, request: TTSRequest) -> TTSResult:
        text = request.text.strip()

        if not text:
            raise ValueError("TTS text must not be empty")

        if not self._is_english(request.language):
            raise CloudflareWorkersAITTSError(
                "Cloudflare Aura-1 currently accepts English requests only."
            )

        if request.voice.strip().lower() not in {"male", "zeus"}:
            raise CloudflareWorkersAITTSError(
                "Cloudflare Aura-1 currently supports the Zeus voice only."
            )

        await self._reserve_daily_characters(len(text))

        url = _API_URL_TEMPLATE.format(
            account_id=self._account_id,
            model_id=_MODEL_ID,
        )

        headers = {
            "Authorization": f"Bearer {self._api_token}",
            "Content-Type": "application/json",
            "Accept": "audio/wav, application/octet-stream",
        }

        payload = {
            "text": text,
            "speaker": "zeus",
            "encoding": "linear16",
            "container": "wav",
        }

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(
                    url,
                    headers=headers,
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise CloudflareWorkersAITTSError(
                "Cloudflare Workers AI TTS request timed out."
            ) from exc
        except httpx.HTTPError as exc:
            raise CloudflareWorkersAITTSError(
                "Cloudflare Workers AI TTS request failed."
            ) from exc

        if response.is_error:
            detail = response.text[:500].strip()
            raise CloudflareWorkersAITTSError(
                f"Cloudflare Workers AI returned HTTP "
                f"{response.status_code}: {detail}"
            )

        audio = response.content

        self._validate_wav(audio)

        return TTSResult(
            audio=audio,
            audio_format="wav",
            sample_rate=None,
        )

    @staticmethod
    def _validate_wav(audio: bytes) -> None:
        if (
            len(audio) < 44
            or audio[:4] not in {b"RIFF", b"RF64"}
            or audio[8:12] != b"WAVE"
        ):
            raise CloudflareWorkersAITTSError(
                "Cloudflare Aura-1 did not return a valid WAV container."
            )

        try:
            with wave.open(io.BytesIO(audio), "rb") as wav:
                if wav.getcomptype() != "NONE":
                    raise CloudflareWorkersAITTSError(
                        "Cloudflare returned unsupported WAV compression."
                    )

                if wav.getsampwidth() != 2:
                    raise CloudflareWorkersAITTSError(
                        "Cloudflare WAV must contain 16-bit PCM audio."
                    )

                if wav.getnchannels() < 1:
                    raise CloudflareWorkersAITTSError(
                        "Cloudflare WAV contains invalid channel metadata."
                    )

                if wav.getframerate() < 1 or wav.getnframes() < 1:
                    raise CloudflareWorkersAITTSError(
                        "Cloudflare WAV contains invalid audio metadata."
                    )

        except (wave.Error, EOFError) as exc:
            raise CloudflareWorkersAITTSError(
                "Cloudflare returned a malformed WAV audio file."
            ) from exc

    async def _reserve_daily_characters(
        self,
        character_count: int,
    ) -> None:
        async with self._usage_lock:
            today = datetime.now(timezone.utc).date()

            if today != self._usage_day:
                self._usage_day = today
                self._reserved_characters = 0

            requested_total = (
                self._reserved_characters + character_count
            )

            if requested_total > self._daily_character_limit:
                remaining = max(
                    0,
                    self._daily_character_limit - self._reserved_characters,
                )
                raise CloudflareWorkersAITTSError(
                    "Cloudflare Aura-1 daily local safety limit reached; "
                    f"{remaining} characters remain. No request was sent."
                )

            self._reserved_characters = requested_total

    @staticmethod
    def _is_english(language: str) -> bool:
        normalized = (
            language.strip().replace("_", "-").lower()
        )
        return (
            normalized == "english"
            or normalized == "en"
            or normalized.startswith("en-")
        )


__all__ = [
    "CloudflareWorkersAITTSError",
    "CloudflareWorkersAITTSProvider",
]
