from __future__ import annotations

from src.config import InterestsConfig
from src.editorial.curator import _round_robin_fallback, filter_blocked_items
from src.editorial.prompts import build_script_prompt
from src.editorial.scriptwriter import (
    _LLMDialogueTurn,
    build_show_notes,
    normalize_llm_turn,
    sanitize_spoken_text,
)
from src.models import CuratedItem, NewsletterItem


def test_sanitize_spoken_text_removes_urls_and_markdown() -> None:
    dirty = "Check out **FastTS** at https://github.com/example/fast-ts and `www.example.com/demo` today!"
    clean = sanitize_spoken_text(dirty)
    assert "http" not in clean.lower()
    assert "www." not in clean.lower()
    assert "**" not in clean
    assert "`" not in clean
    assert "FastTS" in clean


def test_normalize_llm_turn_clamps_bounds_and_normalizes_speaker() -> None:
    raw = _LLMDialogueTurn(
        speaker="HOST_B",
        text="Look at **this** https://example.com update!",
        style="",
        pause_after_ms=50,
        topic_index=-2,
    )
    turn = normalize_llm_turn(raw)
    assert turn is not None
    assert turn.speaker == "host_b"
    assert turn.pause_after_ms == 150
    assert turn.topic_index == 0
    assert turn.style == "conversational and natural"
    assert "https://" not in turn.text


def test_build_show_notes_preserves_exact_urls() -> None:
    items = [
        NewsletterItem(
            edition="TLDR AI",
            category="Headlines",
            title="FastTS & Rust <Preview>",
            summary="A fast type checker.",
            url="https://github.com/example/fast-ts?a=1&b=2",
        )
    ]
    md, html_notes = build_show_notes(items, "今日精彩速览", lang="zh")
    assert "https://github.com/example/fast-ts?a=1&b=2" in md
    assert "本期资讯原文链接" in md
    assert "https://github.com/example/fast-ts?a=1&amp;b=2" in html_notes
    assert "FastTS &amp; Rust &lt;Preview&gt;" in html_notes


def test_filter_blocked_items_drops_matching_keywords() -> None:
    items = [
        NewsletterItem(
            edition="TLDR",
            category="Tech",
            title="Join our Free Webinar on Cloud Costs",
            summary="Register today.",
            url="https://example.com/webinar",
        ),
        NewsletterItem(
            edition="TLDR",
            category="Tech",
            title="PostgreSQL 19 Hybrid Search",
            summary="Native BM25 and HNSW.",
            url="https://example.com/pg19",
        ),
    ]
    kept = filter_blocked_items(items, ["webinar", "coupon"])
    assert len(kept) == 1
    assert kept[0].title == "PostgreSQL 19 Hybrid Search"


def test_build_script_prompt_scales_budget_for_deep_dive() -> None:
    interests = InterestsConfig(target_duration_minutes=(15, 20), article_count=(9, 12))
    curated = [
        CuratedItem(
            item=NewsletterItem(
                edition="TLDR AI",
                category="Headlines",
                title=f"Story {i}",
                summary="Technical summary",
                url=f"https://example.com/{i}",
            ),
            relevance_score=9,
            selection_reason="Important",
            discussion_angle="Tradeoffs",
        )
        for i in range(10)
    ]

    zh_prompt = build_script_prompt(curated, interests, lang="zh", episode_date="2026-12-19")
    assert "15~20 分钟" in zh_prompt
    assert "3,900 ~ 5,700 中文字" in zh_prompt
    assert "60 ~ 90 轮对话" in zh_prompt

    en_prompt = build_script_prompt(curated, interests, lang="en", episode_date="2026-12-19")
    assert "15–20 minutes" in en_prompt
    assert "2,250 to 3,300 English words" in en_prompt


def test_round_robin_fallback_spreads_across_editions() -> None:
    items = [
        NewsletterItem(edition="TLDR AI", category="A", title=f"AI-{i}", summary="s", url=f"https://a/{i}")
        for i in range(5)
    ] + [
        NewsletterItem(edition="TLDR", category="B", title=f"Main-{i}", summary="s", url=f"https://b/{i}")
        for i in range(5)
    ] + [
        NewsletterItem(edition="TLDR DevOps", category="C", title=f"Ops-{i}", summary="s", url=f"https://c/{i}")
        for i in range(5)
    ]
    picked = _round_robin_fallback(items, target_count=9)
    assert len(picked) == 9
    editions = {p.edition for p in picked}
    assert editions == {"TLDR AI", "TLDR", "TLDR DevOps"}
    assert sum(1 for p in picked if p.edition == "TLDR AI") == 3
    assert sum(1 for p in picked if p.edition == "TLDR") == 3
    assert sum(1 for p in picked if p.edition == "TLDR DevOps") == 3
