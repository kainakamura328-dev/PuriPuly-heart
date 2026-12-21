
from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from puripuly_heart.core.tts.contracts import (
    TTSProvider,
    TTSRequest,
    TTSResult,
)
from puripuly_heart.domain.events import SelfTurnPresentation
from puripuly_heart.core.orchestrator.configuration import (
    TranslationRuntimeConfigSnapshot,
)


_LOGGER = logging.getLogger(__name__)

_DEFAULT_QUEUE_CAPACITY = 32
_DEFAULT_DEDUP_CAPACITY = 4096
_SHUTDOWN_TIMEOUT_SECONDS = 10.0


class TTSAudioPlaybackPort(Protocol):
    """Port implemented by the desktop audio playback adapter."""

    async def play(self, result: TTSResult) -> None:
        """Play synthesized audio until playback ends."""
        ...


@dataclass(frozen=True, slots=True)
class _QueuedTTS:
    request: TTSRequest
    dedup_key: tuple[UUID, int, int, str, str]


class SelfTurnTTSRuntime:
    """Serial TTS worker for completed English translations."""

    def __init__(
        self,
        *,
        provider: TTSProvider,
        playback: TTSAudioPlaybackPort,
        queue_capacity: int = _DEFAULT_QUEUE_CAPACITY,
        dedup_capacity: int = _DEFAULT_DEDUP_CAPACITY,
    ) -> None:
        if queue_capacity < 1:
            raise ValueError("queue_capacity must be positive")
        if dedup_capacity < 1:
            raise ValueError("dedup_capacity must be positive")

        self._provider = provider
        self._playback = playback

        self._queue: asyncio.Queue[_QueuedTTS | None] = asyncio.Queue(
            maxsize=queue_capacity
        )

        self._worker: asyncio.Task[None] | None = None
        self._closed = False

        self._dedup_capacity = dedup_capacity
        self._enqueued: OrderedDict[
            tuple[UUID, int, int, str, str], None
        ] = OrderedDict()

    async def start(self) -> None:
        if self._closed:
            raise RuntimeError("TTS runtime is closed")

        if self._worker is not None and not self._worker.done():
            return

        self._worker = asyncio.create_task(
            self._run(),
            name="self-turn-tts-worker",
        )

    def enqueue(
        self,
        snapshot: SelfTurnPresentation,
        config_snapshot: TranslationRuntimeConfigSnapshot,
    ) -> None:
        """Queue a completed English translation without I/O."""

        if self._closed:
            return

        if self._worker is None or self._worker.done():
            _LOGGER.warning(
                "TTS request ignored because worker is unavailable"
            )
            return

        if snapshot.status != "complete" or not snapshot.source_closed:
            return

        target_language = (
            str(config_snapshot.value.target_language)
            .strip()
            .lower()
            .replace("_", "-")
        )

        # English output only.
        if target_language != "en" and not target_language.startswith("en-"):
            return

        target = next(
            (
                item
                for item in snapshot.targets
                if (
                    str(item.target_language)
                    .strip()
                    .lower()
                    .replace("_", "-")
                    == target_language
                )
                and item.source_revision == snapshot.source_revision
                and item.status == "ready"
                and item.translation is not None
                and item.translation.translated_text.strip()
            ),
            None,
        )

        if target is None:
            return

        translated_text = target.translation.translated_text.strip()

        dedup_key = (
            snapshot.utterance_id,
            snapshot.turn_generation,
            snapshot.source_revision,
            target_language,
            translated_text,
        )

        if dedup_key in self._enqueued:
            return

        request = TTSRequest(
            text=translated_text,
            language="en",
            voice="male",
        )

        try:
            self._queue.put_nowait(
                _QueuedTTS(
                    request=request,
                    dedup_key=dedup_key,
                )
            )
        except asyncio.QueueFull:
            _LOGGER.warning(
                "TTS queue is full; translation remains available as text"
            )
            return

        self._enqueued[dedup_key] = None
        self._enqueued.move_to_end(dedup_key)

        while len(self._enqueued) > self._dedup_capacity:
            self._enqueued.popitem(last=False)

    def _forget_dedup(
        self,
        dedup_key: tuple[UUID, int, int, str, str],
    ) -> None:
        self._enqueued.pop(dedup_key, None)

    async def close(self) -> None:
        if self._closed:
            return

        self._closed = True
        worker = self._worker

        if worker is None:
            return

        if not worker.done():
            # Discard pending speech during shutdown.
            while True:
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    break
                else:
                    self._queue.task_done()

            self._queue.put_nowait(None)

            try:
                await asyncio.wait_for(
                    asyncio.shield(worker),
                    timeout=_SHUTDOWN_TIMEOUT_SECONDS,
                )
            except asyncio.TimeoutError:
                _LOGGER.warning(
                    "TTS worker did not stop in time; cancelling it"
                )
                worker.cancel()
                try:
                    await worker
                except asyncio.CancelledError:
                    pass
            except asyncio.CancelledError:
                if not worker.done():
                    worker.cancel()
                raise

        self._worker = None

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()

            try:
                if item is None:
                    return

                await self._synthesize_and_play(item.request)

            except asyncio.CancelledError:
                if item is not None:
                    self._forget_dedup(item.dedup_key)
                raise

            except Exception:
                if item is not None:
                    self._forget_dedup(item.dedup_key)

                _LOGGER.exception(
                    "Self-turn TTS synthesis or playback failed"
                )

            finally:
                self._queue.task_done()

    async def _synthesize_and_play(
        self,
        request: TTSRequest,
    ) -> None:
        result = await self._provider.synthesize(request)

        if not result.audio:
            raise RuntimeError("TTS provider returned empty audio")

        await self._playback.play(result)


__all__ = [
    "TTSAudioPlaybackPort",
    "SelfTurnTTSRuntime",
]
