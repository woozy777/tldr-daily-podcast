from __future__ import annotations

import logging
import time

from google import genai
from google.genai import types
from pydantic import BaseModel

from src.config import InterestsConfig
from src.editorial.prompts import build_curation_prompt
from src.models import CuratedItem, NewsletterItem

logger = logging.getLogger(__name__)


# Dedicated LLM output schema without default values or numeric bounds
# so google-genai structured outputs never fail on schema constraints.
class _LLMCuratedPick(BaseModel):
    index: int
    relevance_score: int
    selection_reason: str
    discussion_angle: str


class _LLMCurationResponse(BaseModel):
    picks: list[_LLMCuratedPick]


def _clamp_int(val: int, low: int, high: int) -> int:
    return max(low, min(high, int(val)))


def filter_blocked_items(
    items: list[NewsletterItem],
    block_keywords: list[str],
) -> list[NewsletterItem]:
    """Deterministically drop items matching any configured block keyword."""
    if not block_keywords:
        return list(items)

    lowered_blocks = [kw.strip().lower() for kw in block_keywords if kw.strip()]
    kept: list[NewsletterItem] = []
    for item in items:
        haystack = f"{item.title} {item.summary}".lower()
        if any(kw in haystack for kw in lowered_blocks):
            logger.debug("Filtered out blocked item: %s", item.title)
            continue
        kept.append(item)
    return kept


def curate_items(
    items: list[NewsletterItem],
    interests: InterestsConfig,
    api_key: str,
    model: str = "gemini-3.8-flash",
    max_retries: int = 2,
) -> list[CuratedItem]:
    """Select the top 4-6 most relevant news items using Gemini Flash structured output."""
    filtered = filter_blocked_items(items, interests.block_keywords)
    if not filtered:
        logger.warning("All newsletter items were filtered out by block_keywords.")
        return []

    min_count, max_count = interests.article_count
    if len(filtered) <= min_count:
        logger.info(
            "Only %d candidate item(s) available (<= min %d); keeping all without LLM pruning.",
            len(filtered),
            min_count,
        )
        return [
            CuratedItem(
                item=it,
                relevance_score=8,
                selection_reason="Included as one of today's few clean stories.",
                discussion_angle="Explain what changed, why it matters, and practical developer impact.",
            )
            for it in filtered
        ]

    if not api_key:
        raise ValueError("GEMINI_API_KEY is required for editorial curation.")

    client = genai.Client(api_key=api_key)
    prompt = build_curation_prompt(filtered, interests)

    logger.info(
        "Curating %d-%d stories from %d candidates using %s...",
        min_count,
        max_count,
        len(filtered),
        model,
    )

    parsed: _LLMCurationResponse | None = None
    last_err: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_LLMCurationResponse,
                    temperature=0.3,
                ),
            )
            raw_text = getattr(response, "text", None)
            if not raw_text or not raw_text.strip():
                raise ValueError("Gemini returned an empty curation response.")
            parsed = _LLMCurationResponse.model_validate_json(raw_text)
            break
        except Exception as exc:
            last_err = exc
            if attempt < max_retries:
                backoff = 2.0 * (attempt + 1)
                logger.warning(
                    "Curation attempt %d/%d failed (%s). Retrying in %.1fs...",
                    attempt + 1,
                    max_retries + 1,
                    exc,
                    backoff,
                )
                time.sleep(backoff)

    curated: list[CuratedItem] = []
    seen_indices: set[int] = set()

    if parsed is not None:
        for pick in parsed.picks:
            if 0 <= pick.index < len(filtered) and pick.index not in seen_indices:
                seen_indices.add(pick.index)
                curated.append(
                    CuratedItem(
                        item=filtered[pick.index],
                        relevance_score=_clamp_int(pick.relevance_score, 1, 10),
                        selection_reason=pick.selection_reason.strip() or "Relevant tech story.",
                        discussion_angle=pick.discussion_angle.strip()
                        or "Explain key technical shift and practical impact.",
                    )
                )
            if len(curated) >= max_count:
                break

    if not curated:
        logger.warning(
            "LLM curation yielded no valid picks (last_err=%s); falling back to top %d items.",
            last_err,
            min_count,
        )
        curated = [
            CuratedItem(
                item=it,
                relevance_score=7,
                selection_reason="Fallback top candidate.",
                discussion_angle="Highlight core technical takeaway and real-world impact.",
            )
            for it in filtered[:min_count]
        ]

    logger.info("Curated %d stories for today's episode.", len(curated))
    return curated
