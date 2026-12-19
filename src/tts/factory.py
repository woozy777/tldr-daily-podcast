from __future__ import annotations

import logging
from pathlib import Path
from typing import Literal

from src.config import AppSettings, InterestsConfig
from src.models import EpisodeScript
from src.tts.base import TTSError, TTSProvider, TTSQuotaExceededError
from src.tts.edge_tts_provider import EdgeTTSProvider
from src.tts.gemini_tts import GeminiTTSProvider

logger = logging.getLogger(__name__)


class AutoFallbackTTSProvider(TTSProvider):
    """Tries primary Gemini TTS first; seamlessly falls back to Edge-TTS for the whole episode."""

    name = "auto"

    def __init__(self, primary: TTSProvider, fallback: TTSProvider) -> None:
        self.primary = primary
        self.fallback = fallback
        self.last_used_engine: str = primary.name

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        try:
            wav_path = self.primary.synthesize(script, work_dir)
            self.last_used_engine = self.primary.name
            return wav_path
        except TTSQuotaExceededError as exc:
            logger.warning(
                "Primary TTS (%s) hit quota/rate limit: %s. "
                "Gracefully falling back to %s for the entire episode.",
                self.primary.name,
                exc,
                self.fallback.name,
            )
        except Exception as exc:
            logger.warning(
                "Primary TTS (%s) failed unexpectedly (%s: %s). "
                "Gracefully falling back to %s for the entire episode.",
                self.primary.name,
                type(exc).__name__,
                exc,
                self.fallback.name,
                exc_info=True,
            )

        wav_path = self.fallback.synthesize(script, work_dir)
        self.last_used_engine = self.fallback.name
        return wav_path


def create_tts_provider(
    mode: Literal["auto", "gemini", "edge"],
    settings: AppSettings,
    interests: InterestsConfig,
) -> TTSProvider:
    """Build the configured TTS provider instance."""
    edge_provider = EdgeTTSProvider(interests=interests)

    if mode == "edge":
        return edge_provider

    if mode == "gemini":
        return GeminiTTSProvider(
            api_key=settings.gemini_api_key,
            interests=interests,
            model=settings.gemini_tts_model,
            fallback_model=settings.gemini_tts_fallback_model,
        )

    # mode == "auto"
    if not settings.gemini_api_key:
        logger.warning("GEMINI_API_KEY missing in auto mode; using Edge-TTS directly.")
        return edge_provider

    gemini_provider = GeminiTTSProvider(
        api_key=settings.gemini_api_key,
        interests=interests,
        model=settings.gemini_tts_model,
        fallback_model=settings.gemini_tts_fallback_model,
    )
    return AutoFallbackTTSProvider(primary=gemini_provider, fallback=edge_provider)
