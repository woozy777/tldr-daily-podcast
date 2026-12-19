from __future__ import annotations

import logging
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from src.config import AppSettings
from src.models import EpisodeRecord

logger = logging.getLogger(__name__)


def format_itunes_duration(total_seconds: int) -> str:
    """Format duration as HH:MM:SS (or MM:SS) per Apple Podcasts specification."""
    seconds = max(0, int(total_seconds))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _cdata(text: str) -> str:
    safe = text.replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{safe}]]>"


def write_robots_txt(public_dir: Path) -> Path:
    """Write a restrictive robots.txt so personal feeds are not indexed by crawlers."""
    robots_path = public_dir / "robots.txt"
    robots_path.write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    return robots_path


def build_rss_feed(
    episodes: list[EpisodeRecord],
    settings: AppSettings,
    public_dir: Path,
) -> Path:
    """Generate a standards-compliant Podcast RSS 2.0 feed with iTunes & Atom tags."""
    public_dir.mkdir(parents=True, exist_ok=True)
    base_url = settings.podcast_base_url.rstrip("/")
    feed_url = f"{base_url}/{settings.feed_filename}"
    cover_url = f"{base_url}/cover.jpg"
    now_rfc2822 = format_datetime(datetime.now(timezone.utc))

    primary_lang = "zh-cn" if settings.default_lang == "zh" else "en-us"
    if episodes:
        primary_lang = "zh-cn" if episodes[0].lang == "zh" else "en-us"

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"',
        '  xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"',
        '  xmlns:atom="http://www.w3.org/2005/Atom"',
        '  xmlns:content="http://purl.org/rss/1.0/modules/content/">',
        "  <channel>",
        f"    <title>{escape(settings.podcast_title)}</title>",
        f"    <link>{escape(base_url)}/</link>",
        f"    <description>{escape(settings.podcast_description)}</description>",
        f"    <language>{primary_lang}</language>",
        f"    <lastBuildDate>{now_rfc2822}</lastBuildDate>",
        "    <generator>TLDR Daily Podcast Generator</generator>",
        f"    <atom:link href={quoteattr(feed_url)} rel=\"self\" type=\"application/rss+xml\" />",
        f"    <itunes:author>{escape(settings.podcast_author)}</itunes:author>",
        f"    <itunes:summary>{escape(settings.podcast_description)}</itunes:summary>",
        "    <itunes:explicit>false</itunes:explicit>",
        "    <itunes:block>yes</itunes:block>",
        "    <itunes:type>episodic</itunes:type>",
        '    <itunes:category text="Technology" />',
        f"    <itunes:image href={quoteattr(cover_url)} />",
        "    <image>",
        f"      <url>{escape(cover_url)}</url>",
        f"      <title>{escape(settings.podcast_title)}</title>",
        f"      <link>{escape(base_url)}/</link>",
        "    </image>",
    ]

    for ep in episodes:
        audio_url = f"{base_url}/{ep.audio_filename.lstrip('/')}"
        duration_str = format_itunes_duration(ep.duration_seconds)
        lines.extend(
            [
                "    <item>",
                f"      <title>{escape(ep.title)}</title>",
                f'      <guid isPermaLink="false">{escape(ep.guid)}</guid>',
                f"      <pubDate>{escape(ep.pub_date_rfc2822)}</pubDate>",
                f"      <description>{_cdata(ep.show_notes_html)}</description>",
                f"      <content:encoded>{_cdata(ep.show_notes_html)}</content:encoded>",
                f'      <enclosure url={quoteattr(audio_url)} length="{ep.file_size_bytes}" type="audio/mpeg" />',
                f"      <itunes:title>{escape(ep.title)}</itunes:title>",
                f"      <itunes:summary>{escape(ep.summary)}</itunes:summary>",
                f"      <itunes:duration>{duration_str}</itunes:duration>",
                "      <itunes:explicit>false</itunes:explicit>",
                "    </item>",
            ]
        )

    lines.extend(["  </channel>", "</rss>", ""])

    feed_path = public_dir / settings.feed_filename
    feed_path.write_text("\n".join(lines), encoding="utf-8")
    write_robots_txt(public_dir)
    logger.info("Generated RSS feed: %s (%d episode(s)).", feed_path, len(episodes))
    return feed_path
