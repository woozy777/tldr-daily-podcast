from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


class RawEmail(BaseModel):
    """A raw TLDR email fetched from Gmail IMAP."""

    message_id: str
    subject: str
    sender: str
    received_at: datetime
    html_body: str
    text_body: str = ""


class NewsletterItem(BaseModel):
    """A single cleaned, non-sponsored news item extracted from a TLDR email."""

    edition: str = Field(description="TLDR edition name, e.g. 'TLDR', 'TLDR AI'")
    category: str = Field(default="General", description="Newsletter section/category")
    title: str
    summary: str
    url: str
    read_time: Optional[str] = None


class CuratedItem(BaseModel):
    """A selected news item enriched with editorial curation context."""

    item: NewsletterItem
    relevance_score: int = Field(ge=1, le=10)
    selection_reason: str
    discussion_angle: str


class DialogueTurn(BaseModel):
    """A single spoken line in the two-host podcast script."""

    speaker: Literal["host_a", "host_b"]
    text: str = Field(min_length=1, description="Spoken dialogue text without URLs or markdown")
    style: str = Field(
        default="conversational and natural",
        description="Expressive tone/acting cue for TTS",
    )
    pause_after_ms: int = Field(
        default=350,
        ge=150,
        le=1500,
        description="Pause duration in milliseconds after this turn",
    )
    topic_index: int = Field(
        default=0,
        ge=0,
        description="0=intro, 1..N=topic segments, 99=outro (used for safe TTS chunking)",
    )


class EpisodeScript(BaseModel):
    """Complete structured podcast episode script and show notes."""

    date: str = Field(description="Episode date YYYY-MM-DD in Asia/Shanghai")
    lang: Literal["zh", "en"]
    episode_title: str
    episode_summary: str
    selected_items: list[NewsletterItem]
    turns: list[DialogueTurn]
    show_notes_markdown: str = ""
    show_notes_html: str = ""


class EpisodeRecord(BaseModel):
    """Metadata for a published episode stored in public/episodes.json."""

    guid: str
    date: str  # YYYY-MM-DD
    lang: Literal["zh", "en"]
    title: str
    summary: str
    show_notes_html: str
    audio_filename: str  # Relative path inside public/, e.g. "audio/2026-12-17-zh.mp3"
    duration_seconds: int
    file_size_bytes: int
    pub_date_rfc2822: str
    tts_engine: str
