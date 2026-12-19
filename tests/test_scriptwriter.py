from __future__ import annotations

from src.editorial.curator import filter_blocked_items
from src.editorial.scriptwriter import (
    _LLMDialogueTurn,
    build_show_notes,
    normalize_llm_turn,
    sanitize_spoken_text,
)
from src.models import NewsletterItem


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
