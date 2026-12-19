from __future__ import annotations

import html
import logging
import re
import time
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel

from src.config import InterestsConfig
from src.editorial.prompts import build_script_prompt
from src.models import CuratedItem, DialogueTurn, EpisodeScript, NewsletterItem

logger = logging.getLogger(__name__)

URL_LEAK_RE = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)
MARKDOWN_DECORATION_RE = re.compile(r"(\*\*|__|`+)")


# Dedicated LLM output schema without defaults or numeric bounds
# so google-genai structured outputs never fail on schema restrictions.
class _LLMDialogueTurn(BaseModel):
    speaker: str
    text: str
    style: str
    pause_after_ms: int
    topic_index: int


class _LLMScriptResponse(BaseModel):
    episode_title: str
    episode_summary: str
    turns: list[_LLMDialogueTurn]


def sanitize_spoken_text(text: str) -> str:
    """Ensure spoken dialogue contains no leaked URLs or Markdown symbols."""
    cleaned = URL_LEAK_RE.sub("", text)
    cleaned = MARKDOWN_DECORATION_RE.sub("", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    return cleaned


def normalize_llm_turn(raw: _LLMDialogueTurn) -> DialogueTurn | None:
    """Validate and clamp a raw LLM dialogue turn into a strict DialogueTurn."""
    sanitized = sanitize_spoken_text(raw.text)
    if not sanitized:
        return None
    speaker_low = raw.speaker.strip().lower()
    speaker: Literal["host_a", "host_b"] = "host_b" if "b" in speaker_low else "host_a"
    pause_ms = max(150, min(1500, int(raw.pause_after_ms)))
    topic_idx = max(0, int(raw.topic_index))
    style = raw.style.strip() or "conversational and natural"
    return DialogueTurn(
        speaker=speaker,
        text=sanitized,
        style=style,
        pause_after_ms=pause_ms,
        topic_index=topic_idx,
    )


def build_show_notes(
    selected_items: list[NewsletterItem],
    episode_summary: str,
    lang: Literal["zh", "en"],
) -> tuple[str, str]:
    """Deterministically build Markdown and HTML Show Notes with accurate source URLs."""
    heading = "本期资讯原文链接" if lang == "zh" else "Featured Stories & Links"

    md_lines = [episode_summary.strip(), "", f"### {heading}", ""]
    html_parts = [
        f"<p>{html.escape(episode_summary.strip())}</p>",
        f"<h3>{html.escape(heading)}</h3>",
        "<ul>",
    ]

    for item in selected_items:
        edition_tag = f"[{item.edition}] " if item.edition else ""
        md_lines.append(f"- {edition_tag}[{item.title}]({item.url})")
        html_parts.append(
            f"<li>{html.escape(edition_tag)}"
            f'<a href="{html.escape(item.url, quote=True)}">{html.escape(item.title)}</a>'
            f"</li>"
        )

    html_parts.append("</ul>")
    return "\n".join(md_lines), "\n".join(html_parts)


def generate_episode_script(
    curated_items: list[CuratedItem],
    interests: InterestsConfig,
    lang: Literal["zh", "en"],
    episode_date: str,
    api_key: str,
    model: str = "gemini-3.8-flash",
    max_retries: int = 2,
) -> EpisodeScript:
    """Generate a natural two-host conversational script and verified Show Notes."""
    if not curated_items:
        raise ValueError("Cannot generate a script from an empty list of curated items.")
    if not api_key:
        raise ValueError("GEMINI_API_KEY is required for script generation.")

    client = genai.Client(api_key=api_key)
    prompt = build_script_prompt(curated_items, interests, lang, episode_date)

    logger.info(
        "Generating %s two-host podcast script for %s (%d stories) with %s...",
        lang,
        episode_date,
        len(curated_items),
        model,
    )

    parsed: _LLMScriptResponse | None = None
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_LLMScriptResponse,
                    temperature=0.85,
                ),
            )
            raw_text = getattr(response, "text", None)
            if not raw_text or not raw_text.strip():
                raise ValueError("Gemini returned an empty script response.")
            parsed = _LLMScriptResponse.model_validate_json(raw_text)
            break
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                backoff = 2.0 * (attempt + 1)
                logger.warning(
                    "Script generation attempt %d/%d failed (%s). Retrying in %.1fs...",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                    backoff,
                )
                time.sleep(backoff)

    if parsed is None:
        raise RuntimeError(
            f"Script generation failed after {max_retries + 1} attempts: {last_err}"
        ) from last_err

    cleaned_turns: list[DialogueTurn] = []
    for raw_turn in parsed.turns:
        normalized = normalize_llm_turn(raw_turn)
        if normalized is not None:
            cleaned_turns.append(normalized)

    if not cleaned_turns:
        raise RuntimeError("Script generation produced zero valid dialogue turns.")

    selected_items = [c.item for c in curated_items]
    md_notes, html_notes = build_show_notes(selected_items, parsed.episode_summary, lang)

    return EpisodeScript(
        date=episode_date,
        lang=lang,
        episode_title=parsed.episode_title.strip(),
        episode_summary=parsed.episode_summary.strip(),
        selected_items=selected_items,
        turns=cleaned_turns,
        show_notes_markdown=md_notes,
        show_notes_html=html_notes,
    )
