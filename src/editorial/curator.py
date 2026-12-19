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


def _is_transient_capacity_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(tok in msg for tok in ("503", "unavailable", "429", "resource_exhausted", "overloaded"))


def _round_robin_fallback(items: list[NewsletterItem], target_count: int) -> list[NewsletterItem]:
    """Select items evenly across distinct TLDR editions and categories when all LLMs fail."""
    buckets: dict[tuple[str, str], list[NewsletterItem]] = {}
    for item in items:
        key = (item.edition, item.category)
        buckets.setdefault(key, []).append(item)

    # First pass: maximize edition diversity by ordering buckets round-robin by edition
    editions_map: dict[str, list[list[NewsletterItem]]] = {}
    for (edition, _category), group in buckets.items():
        editions_map.setdefault(edition, []).append(list(group))

    picked: list[NewsletterItem] = []
    while len(picked) < target_count:
        progressed = False
        for edition in list(editions_map.keys()):
            cat_groups = editions_map[edition]
            if not cat_groups:
                continue
            # Rotate category queues inside this edition so successive picks hit different sections
            group = cat_groups.pop(0)
            if group:
                picked.append(group.pop(0))
                progressed = True
                if group:
                    cat_groups.append(group)
                if len(picked) >= target_count:
                    break
        if not progressed:
            break

    return picked


def curate_items(
    items: list[NewsletterItem],
    interests: InterestsConfig,
    api_key: str,
    model: str = "gemini-3.8-flash",
    max_retries: int = 2,
) -> list[CuratedItem]:
    """Select the top 9-12 most relevant news items using Gemini Flash structured output."""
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
    candidate_models = list(dict.fromkeys([model, "gemini-3.5-flash-lite", "gemini-2.5-flash"]))

    logger.info(
        "Curating %d-%d stories from %d candidates (models: %s)...",
        min_count,
        max_count,
        len(filtered),
        ", ".join(candidate_models),
    )

    parsed: _LLMCurationResponse | None = None
    last_err: Exception | None = None
    for current_model in candidate_models:
        model_attempts = max(1, max_retries + 1)
        for attempt in range(model_attempts):
            try:
                response = client.models.generate_content(
                    model=current_model,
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
                logger.info("Curation succeeded using model %s.", current_model)
                break
            except Exception as exc:
                last_err = exc
                is_cap = _is_transient_capacity_error(exc)
                # Switch to the next fallback model faster on 503/429 (max 2 attempts per model)
                if is_cap and attempt >= 1:
                    logger.warning(
                        "Model %s hit capacity error (%s); switching to next fallback model...",
                        current_model,
                        exc,
                    )
                    break
                if attempt < model_attempts - 1:
                    backoff = 3.0 * (attempt + 1)
                    logger.warning(
                        "Curation on %s attempt %d/%d failed (%s). Retrying in %.1fs...",
                        current_model,
                        attempt + 1,
                        model_attempts,
                        exc,
                        backoff,
                    )
                    time.sleep(backoff)
        if parsed is not None:
            break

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
        fallback_target = min(len(filtered), max(min_count, (min_count + max_count) // 2))
        fallback_items = _round_robin_fallback(filtered, fallback_target)
        logger.warning(
            "LLM curation yielded no valid picks (last_err=%s); using cross-edition round-robin fallback (%d items).",
            last_err,
            len(fallback_items),
        )
        curated = [
            CuratedItem(
                item=it,
                relevance_score=7,
                selection_reason="Cross-edition round-robin fallback candidate.",
                discussion_angle="Highlight core technical takeaway and real-world impact.",
            )
            for it in fallback_items
        ]

    logger.info("Curated %d stories for today's episode.", len(curated))
    return curated
