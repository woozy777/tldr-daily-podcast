from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class HostPersona(BaseModel):
    name: str
    role: str
    gemini_voice: str
    edge_voice: str


class LanguageHostPair(BaseModel):
    host_a: HostPersona
    host_b: HostPersona


class InterestsConfig(BaseModel):
    target_duration_minutes: tuple[int, int] = (5, 8)
    article_count: tuple[int, int] = (4, 6)
    topics: dict[str, int] = Field(default_factory=dict)
    boost_keywords: list[str] = Field(default_factory=list)
    block_keywords: list[str] = Field(default_factory=list)
    hosts: dict[str, LanguageHostPair] = Field(default_factory=dict)


class AppSettings(BaseModel):
    # Gmail IMAP
    gmail_user: str = ""
    gmail_app_password: str = ""
    gmail_mailbox: str = "[Gmail]/All Mail"

    # Gemini API (Free Tier)
    gemini_api_key: str = ""
    gemini_text_model: str = "gemini-3.8-flash"
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    gemini_tts_fallback_model: str = "gemini-3.8-flash-lite-tts"

    # TTS provider routing
    tts_provider: Literal["auto", "gemini", "edge"] = "auto"

    # Podcast publishing & privacy
    podcast_base_url: str = ""
    feed_filename: str = "feed.xml"
    podcast_title: str = "TLDR Daily Podcast"
    podcast_author: str = "TLDR Daily Personal"
    podcast_description: str = (
        "Personal zero-cost daily tech briefing generated from TLDR newsletters."
    )

    # Audio & pipeline defaults
    default_lang: Literal["zh", "en"] = "zh"
    audio_bitrate: str = "64k"
    audio_channels: int = 1
    loudnorm_target_lufs: float = -16.0
    retention_days: int = 21
    lookback_hours: int = 24

    # Paths
    interests_path: Path = PROJECT_ROOT / "config" / "interests.yaml"
    public_dir: Path = PROJECT_ROOT / "public"
    output_dir: Path = PROJECT_ROOT / "output"
    assets_dir: Path = PROJECT_ROOT / "assets"
    manifest_path: Path | None = None

    @field_validator("feed_filename")
    @classmethod
    def _validate_feed_filename(cls, v: str) -> str:
        name = v.strip()
        if not name:
            raise ValueError("FEED_FILENAME must not be empty.")
        if "/" in name or "\\" in name or ".." in name or Path(name).name != name:
            raise ValueError(
                f"Invalid FEED_FILENAME '{v}': must be a plain filename without path separators or '..'."
            )
        return name

    def validate_for_run(
        self,
        *,
        dry_run: bool,
        needs_gmail: bool,
        needs_llm: bool,
        tts_mode: str,
    ) -> None:
        """Fail fast at startup if any required environment configuration is missing."""
        missing: list[str] = []
        if needs_gmail:
            if not self.gmail_user:
                missing.append("GMAIL_USER")
            if not self.gmail_app_password:
                missing.append("GMAIL_APP_PASSWORD")
        if needs_llm and not self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if not dry_run:
            if tts_mode == "gemini" and not self.gemini_api_key:
                missing.append("GEMINI_API_KEY")
            if not self.podcast_base_url or not self.podcast_base_url.startswith(("http://", "https://")):
                missing.append("PODCAST_BASE_URL (must be a valid http(s):// URL)")
        if missing:
            raise ValueError(
                "Missing required configuration before pipeline start: "
                + ", ".join(dict.fromkeys(missing))
            )

    @classmethod
    def from_env(cls) -> "AppSettings":
        load_dotenv(PROJECT_ROOT / ".env", override=False)

        def _env_str(name: str, default: str) -> str:
            val = os.getenv(name)
            return val.strip() if val and val.strip() else default

        def _env_int(name: str, default: int) -> int:
            val = os.getenv(name)
            if val and val.strip():
                return int(val.strip())
            return default

        def _env_float(name: str, default: float) -> float:
            val = os.getenv(name)
            if val and val.strip():
                return float(val.strip())
            return default

        tts_raw = _env_str("TTS_PROVIDER", "auto").lower()
        if tts_raw not in ("auto", "gemini", "edge"):
            tts_raw = "auto"

        lang_raw = _env_str("DEFAULT_LANG", "zh").lower()
        if lang_raw not in ("zh", "en"):
            lang_raw = "zh"

        manifest_env = _env_str("MANIFEST_PATH", "")
        manifest_path = Path(manifest_env) if manifest_env else None

        return cls(
            gmail_user=_env_str("GMAIL_USER", ""),
            gmail_app_password=_env_str("GMAIL_APP_PASSWORD", ""),
            gmail_mailbox=_env_str("GMAIL_MAILBOX", "[Gmail]/All Mail"),
            gemini_api_key=_env_str("GEMINI_API_KEY", ""),
            gemini_text_model=_env_str("GEMINI_TEXT_MODEL", "gemini-3.8-flash"),
            gemini_tts_model=_env_str("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts"),
            gemini_tts_fallback_model=_env_str(
                "GEMINI_TTS_FALLBACK_MODEL", "gemini-3.8-flash-lite-tts"
            ),
            tts_provider=tts_raw,  # type: ignore[arg-type]
            podcast_base_url=_env_str("PODCAST_BASE_URL", "").rstrip("/"),
            feed_filename=_env_str("FEED_FILENAME", "feed.xml"),
            podcast_title=_env_str("PODCAST_TITLE", "TLDR Daily Podcast"),
            podcast_author=_env_str("PODCAST_AUTHOR", "TLDR Daily Personal"),
            podcast_description=_env_str(
                "PODCAST_DESCRIPTION",
                "Personal zero-cost daily tech briefing generated from TLDR newsletters.",
            ),
            default_lang=lang_raw,  # type: ignore[arg-type]
            audio_bitrate=_env_str("AUDIO_BITRATE", "64k"),
            audio_channels=_env_int("AUDIO_CHANNELS", 1),
            loudnorm_target_lufs=_env_float("LOUDNORM_TARGET_LUFS", -16.0),
            retention_days=_env_int("RETENTION_DAYS", 21),
            lookback_hours=_env_int("LOOKBACK_HOURS", 24),
            manifest_path=manifest_path,
        )


def load_interests(path: Path | None = None) -> InterestsConfig:
    config_path = path or (PROJECT_ROOT / "config" / "interests.yaml")
    with config_path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return InterestsConfig.model_validate(raw)
