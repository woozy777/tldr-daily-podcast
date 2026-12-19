from __future__ import annotations

import base64
import logging
import re
import time
from pathlib import Path
from typing import Any

from google import genai
from pydub import AudioSegment

from src.audio.postprocess import load_audio_segment
from src.config import InterestsConfig
from src.models import DialogueTurn, EpisodeScript
from src.tts.base import TTSError, TTSProvider, TTSQuotaExceededError, chunk_dialogue_turns

logger = logging.getLogger(__name__)

PCM_RATE_RE = re.compile(r"rate=(\d+)", re.IGNORECASE)
DEFAULT_PCM_SAMPLE_RATE = 24000


def _is_quota_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in (
            "429",
            "resource_exhausted",
            "quota",
            "rate limit",
            "too many requests",
        )
    )


def _extract_audio_payload(interaction: Any) -> tuple[bytes, str, int | None, int | None]:
    """Extract (raw_audio_bytes, mime_type, sample_rate, channels) from a Gemini Interactions response."""
    output_audio = getattr(interaction, "output_audio", None)
    if output_audio is not None:
        mime_type = str(getattr(output_audio, "mime_type", "") or "")
        sample_rate = getattr(output_audio, "sample_rate", None)
        channels = getattr(output_audio, "channels", None)
        data = getattr(output_audio, "data", None)
        if isinstance(data, bytes) and data:
            return data, mime_type, sample_rate, channels
        if isinstance(data, str) and data:
            return base64.b64decode(data), mime_type, sample_rate, channels

    # Fallback inspection for alternative SDK response structures
    outputs = getattr(interaction, "outputs", None) or []
    for item in outputs:
        mime_type = str(getattr(item, "mime_type", "") or "")
        sample_rate = getattr(item, "sample_rate", None)
        channels = getattr(item, "channels", None)
        data = getattr(item, "data", None)
        if isinstance(data, bytes) and data:
            return data, mime_type, sample_rate, channels
        if isinstance(data, str) and data:
            return base64.b64decode(data), mime_type, sample_rate, channels

    raise TTSError("Gemini TTS response did not contain audio data.")


def _has_container_header(audio_bytes: bytes) -> bool:
    """Return True if audio bytes start with a known container magic header."""
    return (
        audio_bytes.startswith(b"RIFF")
        or audio_bytes.startswith(b"ID3")
        or audio_bytes.startswith(b"\xff\xfb")
        or audio_bytes.startswith(b"\xff\xf3")
        or audio_bytes.startswith(b"\xff\xf2")
        or audio_bytes.startswith(b"OggS")
        or audio_bytes.startswith(b"fLaC")
    )


def decode_audio_segment(
    audio_bytes: bytes,
    mime_type: str,
    chunk_path: Path,
    sample_rate: int | None = None,
    channels: int | None = None,
) -> AudioSegment:
    """Decode WAV/MP3/OGG or headerless 16-bit PCM bytes into a pydub AudioSegment."""
    if not audio_bytes:
        raise TTSError("Gemini TTS returned empty audio bytes.")

    mime_low = (mime_type or "").lower()
    is_pcm = ("pcm" in mime_low or "audio/l16" in mime_low) or not _has_container_header(audio_bytes)

    if is_pcm:
        if sample_rate is None:
            rate_match = PCM_RATE_RE.search(mime_low)
            sample_rate = int(rate_match.group(1)) if rate_match else DEFAULT_PCM_SAMPLE_RATE
        ch = channels if channels and channels > 0 else 1
        frame_bytes = 2 * ch
        aligned_len = len(audio_bytes) - (len(audio_bytes) % frame_bytes)
        if aligned_len <= 0:
            raise TTSError("Gemini TTS PCM payload too short to decode.")
        seg = AudioSegment(
            data=audio_bytes[:aligned_len],
            sample_width=2,
            frame_rate=sample_rate,
            channels=ch,
        )
        seg.export(chunk_path, format="wav")
        return seg

    chunk_path.write_bytes(audio_bytes)
    try:
        return load_audio_segment(chunk_path)
    except Exception as exc:
        raise TTSError(f"Failed to decode Gemini audio chunk ({mime_type}): {exc}") from exc


class GeminiTTSProvider(TTSProvider):
    """Primary TTS provider using Gemini 3.8 Flash TTS native multi-speaker synthesis."""

    def __init__(
        self,
        api_key: str,
        interests: InterestsConfig,
        model: str = "gemini-3.8-flash-tts",
        fallback_model: str = "gemini-3.8-flash-lite-tts",
        inter_chunk_delay_sec: float = 2.5,
        max_retries: int = 2,
    ) -> None:
        if not api_key:
            raise TTSError("GEMINI_API_KEY is not configured for GeminiTTSProvider.")
        self.api_key = api_key
        self.interests = interests
        self.model = model
        self.fallback_model = fallback_model
        self.inter_chunk_delay_sec = inter_chunk_delay_sec
        self.max_retries = max_retries
        self.name = f"gemini:{model}"

    def _resolve_speakers(self, lang: str) -> dict[str, tuple[str, str]]:
        """Return mapping: {'host_a': (ascii_speaker_tag, voice_name), 'host_b': (...)}.

        Uses stable ASCII speaker tags ('HostA'/'HostB') for reliable multi-speaker API routing.
        """
        pair = self.interests.hosts.get(lang)
        if pair:
            return {
                "host_a": ("HostA", pair.host_a.gemini_voice),
                "host_b": ("HostB", pair.host_b.gemini_voice),
            }
        return {
            "host_a": ("HostA", "Kore"),
            "host_b": ("HostB", "Puck"),
        }

    def _synthesize_chunk(
        self,
        client: genai.Client,
        model_name: str,
        turns: list[DialogueTurn],
        speaker_map: dict[str, tuple[str, str]],
    ) -> tuple[bytes, str, int | None, int | None]:
        content_blocks = []
        for turn in turns:
            speaker_label, _ = speaker_map[turn.speaker]
            content_blocks.append(
                {
                    "type": "text",
                    "text": turn.text,
                    "annotations": [
                        {
                            "type": "speech_metadata",
                            "speaker": speaker_label,
                            "style": turn.style or "conversational and natural",
                        }
                    ],
                }
            )

        speakers_config = [
            {"speaker": speaker_map["host_a"][0], "voice": speaker_map["host_a"][1]},
            {"speaker": speaker_map["host_b"][0], "voice": speaker_map["host_b"][1]},
        ]

        last_err: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                interaction = client.interactions.create(
                    model=model_name,
                    input=[
                        {
                            "type": "user_input",
                            "content": content_blocks,
                        }
                    ],
                    response_format={"type": "audio"},
                    generation_config={
                        "speech_config": {
                            "speakers": speakers_config,
                        }
                    },
                )
                return _extract_audio_payload(interaction)
            except (TypeError, ValueError, AttributeError) as exc:
                # Fail fast on SDK/schema mismatch instead of wasting retries
                raise TTSError(
                    f"Gemini TTS client/request schema error on {model_name}: {exc}"
                ) from exc
            except Exception as exc:
                last_err = exc
                if _is_quota_error(exc):
                    raise TTSQuotaExceededError(
                        f"Gemini TTS quota/rate limit exceeded on {model_name}: {exc}"
                    ) from exc
                if attempt < self.max_retries:
                    backoff = 2.0 * (attempt + 1)
                    logger.warning(
                        "Gemini TTS transient error on %s (attempt %d/%d): %s. Retrying in %.1fs...",
                        model_name,
                        attempt + 1,
                        self.max_retries + 1,
                        exc,
                        backoff,
                    )
                    time.sleep(backoff)

        raise TTSError(f"Gemini TTS failed on {model_name}: {last_err}") from last_err

    def _run_with_model(
        self,
        client: genai.Client,
        model_name: str,
        chunks: list[list[DialogueTurn]],
        speaker_map: dict[str, tuple[str, str]],
        work_dir: Path,
    ) -> Path:
        combined = AudioSegment.empty()
        chunk_dir = work_dir / "gemini_chunks"
        chunk_dir.mkdir(parents=True, exist_ok=True)

        for idx, chunk in enumerate(chunks):
            logger.info(
                "Synthesizing chunk %d/%d (%d turns) with %s...",
                idx + 1,
                len(chunks),
                len(chunk),
                model_name,
            )
            audio_bytes, mime_type, sample_rate, channels = self._synthesize_chunk(
                client, model_name, chunk, speaker_map
            )
            chunk_path = chunk_dir / f"chunk_{idx:03d}.wav"
            seg = decode_audio_segment(
                audio_bytes,
                mime_type,
                chunk_path,
                sample_rate=sample_rate,
                channels=channels,
            )
            if len(seg) > 30:
                seg = seg.fade_in(10).fade_out(10)

            if idx > 0:
                pause_ms = max(350, min(chunks[idx - 1][-1].pause_after_ms, 800))
                combined += AudioSegment.silent(duration=pause_ms)

            combined += seg

            if idx < len(chunks) - 1 and self.inter_chunk_delay_sec > 0:
                time.sleep(self.inter_chunk_delay_sec)

        output_wav = work_dir / "stitched_gemini.wav"
        combined.export(output_wav, format="wav")
        self.name = f"gemini:{model_name}"
        return output_wav

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        chunks = chunk_dialogue_turns(script.turns, lang=script.lang)
        if not chunks:
            raise TTSError("No dialogue turns to synthesize.")

        speaker_map = self._resolve_speakers(script.lang)
        try:
            client = genai.Client(
                api_key=self.api_key,
                http_options={"api_version": "v1beta"},
            )
        except Exception as exc:
            raise TTSError(f"Failed to initialize Gemini client: {exc}") from exc

        try:
            return self._run_with_model(client, self.model, chunks, speaker_map, work_dir)
        except TTSQuotaExceededError:
            if self.fallback_model and self.fallback_model != self.model:
                logger.warning(
                    "Primary model %s hit quota limit; trying secondary Gemini TTS model %s...",
                    self.model,
                    self.fallback_model,
                )
                return self._run_with_model(
                    client, self.fallback_model, chunks, speaker_map, work_dir
                )
            raise
