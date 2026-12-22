from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.config import AppSettings
from src.models import EpisodeRecord
from src.publish.retention import episode_exists_for_slot, upsert_and_prune_episodes
from src.publish.rss_builder import build_rss_feed, format_itunes_duration


def _make_record(
    ep_date: str,
    lang: str = "zh",
    size: int = 3_456_789,
    suffix: str = "a1b2c3d4",
) -> EpisodeRecord:
    return EpisodeRecord(
        guid=f"tldr-daily-{ep_date}-{lang}-{suffix}",
        date=ep_date,
        lang=lang,  # type: ignore[arg-type]
        title=f"{ep_date} | Tech Briefing",
        summary="Daily summary",
        show_notes_html='<p>Summary</p><ul><li><a href="https://example.com/a">Story A</a></li></ul>',
        audio_filename=f"audio/{ep_date}-{lang}-{suffix}.mp3",
        duration_seconds=385,
        file_size_bytes=size,
        pub_date_rfc2822="Thu, 17 Dec 2026 07:00:00 +0800",
        tts_engine="gemini:gemini-3.8-flash-tts",
    )


def test_format_itunes_duration() -> None:
    assert format_itunes_duration(65) == "01:05"
    assert format_itunes_duration(3661) == "01:01:01"


def test_retention_prunes_older_than_21_days_and_orphans(tmp_path: Path) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True)

    # Step 1: Seed manifest with old episode (27 days earlier)
    old_ep = _make_record("2026-11-20", suffix="old00001")
    (tmp_path / old_ep.audio_filename).write_bytes(b"old-mp3")
    upsert_and_prune_episodes(tmp_path, old_ep, retention_days=21, today=date(2026, 11, 20))

    # Step 2: Write today's new episode + an orphan file, then upsert on 2026-12-17
    new_ep = _make_record("2026-12-17", suffix="new00002")
    (tmp_path / new_ep.audio_filename).write_bytes(b"new-mp3")
    (audio_dir / "orphan-file.mp3").write_bytes(b"orphan")

    active = upsert_and_prune_episodes(tmp_path, new_ep, retention_days=21, today=date(2026, 12, 17))

    assert len(active) == 1
    assert active[0].guid == new_ep.guid
    assert not (tmp_path / old_ep.audio_filename).exists()
    assert not (audio_dir / "orphan-file.mp3").exists()
    assert (tmp_path / new_ep.audio_filename).exists()


def test_retention_same_day_rerun_replaces_superseded_mp3(tmp_path: Path) -> None:
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True)

    ep_v1 = _make_record("2026-12-17", suffix="aaaa1111")
    (tmp_path / ep_v1.audio_filename).write_bytes(b"v1")
    upsert_and_prune_episodes(tmp_path, ep_v1, retention_days=21, today=date(2026, 12, 17))

    ep_v2 = _make_record("2026-12-17", suffix="bbbb2222")
    (tmp_path / ep_v2.audio_filename).write_bytes(b"v2")
    active = upsert_and_prune_episodes(tmp_path, ep_v2, retention_days=21, today=date(2026, 12, 17))

    assert len(active) == 1
    assert active[0].guid == ep_v2.guid
    assert not (tmp_path / ep_v1.audio_filename).exists()
    assert (tmp_path / ep_v2.audio_filename).exists()


def test_retention_refuses_corrupt_manifest(tmp_path: Path) -> None:
    (tmp_path / "episodes.json").write_text("{corrupt json", encoding="utf-8")
    ep = _make_record("2026-12-17")
    with pytest.raises(RuntimeError, match="Refusing to overwrite episode history"):
        upsert_and_prune_episodes(tmp_path, ep, retention_days=21, today=date(2026, 12, 17))


def test_episode_exists_for_slot(tmp_path: Path) -> None:
    assert episode_exists_for_slot(tmp_path, "2026-12-22", "zh") is False

    ep = _make_record("2026-12-22", lang="zh")
    upsert_and_prune_episodes(tmp_path, ep, retention_days=21, today=date(2026, 12, 22))

    assert episode_exists_for_slot(tmp_path, "2026-12-22", "zh") is True
    assert episode_exists_for_slot(tmp_path, "2026-12-22", "en") is False
    assert episode_exists_for_slot(tmp_path, "2026-12-23", "zh") is False


def test_feed_filename_rejects_path_traversal() -> None:
    with pytest.raises(ValidationError):
        AppSettings(feed_filename="../escape.xml")
    with pytest.raises(ValidationError):
        AppSettings(feed_filename="sub/feed.xml")


def test_rss_builder_outputs_valid_podcast_rss(tmp_path: Path) -> None:
    settings = AppSettings(
        podcast_base_url="https://user.github.io/tldr-podcast",
        feed_filename="feed-secret99.xml",
        podcast_title='My "TLDR" Daily',
        default_lang="zh",
    )
    ep = _make_record("2026-12-17", size=4_200_123, suffix="deadbeef")
    feed_path = build_rss_feed([ep], settings, tmp_path)

    assert feed_path.name == "feed-secret99.xml"
    assert (tmp_path / "robots.txt").exists()

    tree = ET.parse(feed_path)
    root = tree.getroot()
    assert root.tag == "rss"

    ns = {
        "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
        "atom": "http://www.w3.org/2005/Atom",
        "content": "http://purl.org/rss/1.0/modules/content/",
    }
    channel = root.find("channel")
    assert channel is not None
    assert channel.findtext("itunes:block", namespaces=ns) == "yes"

    item = channel.find("item")
    assert item is not None
    enclosure = item.find("enclosure")
    assert enclosure is not None
    assert enclosure.attrib["length"] == "4200123"
    assert enclosure.attrib["type"] == "audio/mpeg"
    assert (
        enclosure.attrib["url"]
        == "https://user.github.io/tldr-podcast/audio/2026-12-17-zh-deadbeef.mp3"
    )
    assert item.findtext("itunes:duration", namespaces=ns) == "06:25"
    assert "https://example.com/a" in (item.findtext("description") or "")
