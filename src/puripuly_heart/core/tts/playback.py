
from __future__ import annotations

import asyncio
import io
import logging
import wave
from dataclasses import dataclass

import numpy as np

from puripuly_heart.core.tts.contracts import TTSResult

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class SoundDevicePlayback:
    """Play PCM WAV audio through the system's default output device."""

    device: int | str | None = None

    async def play(self, result: TTSResult) -> None:
        if not result.audio:
            raise ValueError("TTS audio payload is empty")

        await asyncio.to_thread(self._play_blocking, result)

    @staticmethod
    def _decode_wav(audio_bytes: bytes) -> tuple[np.ndarray, int]:
        try:
            with wave.open(io.BytesIO(audio_bytes), "rb") as wav:
                if wav.getcomptype() != "NONE":
                    raise RuntimeError(
                        f"Unsupported WAV compression: {wav.getcomptype()}"
                    )

                channels = wav.getnchannels()
                sample_width = wav.getsampwidth()
                sample_rate = wav.getframerate()
                frame_count = wav.getnframes()
                raw_audio = wav.readframes(frame_count)

        except (wave.Error, EOFError) as exc:
            raise RuntimeError(
                "Unable to decode TTS audio as a PCM WAV file"
            ) from exc

        if channels < 1 or sample_rate < 1 or frame_count < 1:
            raise RuntimeError("TTS WAV contains invalid audio metadata")

        if sample_width != 2:
            raise RuntimeError(
                "TTS WAV must contain 16-bit PCM samples; "
                f"received {sample_width * 8}-bit samples"
            )

        expected_bytes = frame_count * channels * sample_width

        if len(raw_audio) != expected_bytes:
            raise RuntimeError(
                "TTS WAV audio data is incomplete: "
                f"expected {expected_bytes} bytes, "
                f"received {len(raw_audio)}"
            )

        audio = np.frombuffer(raw_audio, dtype="<i2").astype(np.float32)
        audio /= 32768.0
        audio = audio.reshape(frame_count, channels)

        return audio, sample_rate

    def _play_blocking(self, result: TTSResult) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise RuntimeError(
                "TTS playback requires the project's sounddevice package"
            ) from exc

        audio, wav_sample_rate = self._decode_wav(result.audio)

        if (
            result.sample_rate is not None
            and result.sample_rate != wav_sample_rate
        ):
            raise RuntimeError(
                "TTS sample rate does not match WAV header: "
                f"{result.sample_rate} != {wav_sample_rate}"
            )

        try:
            sd.play(
                audio,
                samplerate=wav_sample_rate,
                device=self.device,
                blocking=True,
            )

        except Exception as exc:
            try:
                sd.stop()
            except Exception:
                _LOGGER.exception("Unable to stop failed TTS playback")

            _LOGGER.exception("Unable to play synthesized TTS audio")
            raise RuntimeError(
                "System audio output is unavailable"
            ) from exc

        finally:
            # Ensure no residual playback remains after this operation.
            try:
                sd.stop()
            except Exception:
                _LOGGER.exception("TTS playback cleanup failed")


__all__ = ["SoundDevicePlayback"]
