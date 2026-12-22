from __future__ import annotations

import argparse
import hashlib
import logging
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from typing import Literal

from src.audio.postprocess import ensure_ffmpeg_available, master_to_mp3
from src.config import PROJECT_ROOT, AppSettings, load_interests
from src.editorial.curator import curate_items
from src.editorial.scriptwriter import generate_episode_script
from src.ingest.gmail_client import fetch_recent_tldr_emails
from src.ingest.html_parser import parse_tldr_emails, parse_tldr_html
from src.models import EpisodeRecord, EpisodeScript, NewsletterItem
from src.publish.cover import ensure_cover_art
from src.publish.retention import episode_exists_for_slot, upsert_and_prune_episodes
from src.publish.rss_builder import build_rss_feed
from src.tts.factory import AutoFallbackTTSProvider, create_tts_provider

CST = timezone(timedelta(hours=8))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("tldr_podcast")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="TLDR Daily Podcast — Zero-cost personal daily tech podcast generator."
    )
    parser.add_argument(
        "--lang",
        choices=["zh", "en"],
        default=None,
        help="Podcast script language (defaults to DEFAULT_LANG env or 'zh').",
    )
    parser.add_argument(
        "--tts",
        choices=["auto", "gemini", "edge"],
        default=None,
        help="TTS engine routing mode (defaults to TTS_PROVIDER env or 'auto').",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=None,
        help="Lookback window in hours for Gmail TLDR emails (default: 24).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch, curate, and output conversational script + Show Notes only (skip TTS & RSS).",
    )
    parser.add_argument(
        "--mock-emails",
        action="store_true",
        help="Use built-in sample TLDR HTML fixture instead of connecting to Gmail IMAP.",
    )
    parser.add_argument(
        "--input-html",
        type=Path,
        default=None,
        help="Parse a local TLDR HTML email file instead of connecting to Gmail IMAP.",
    )
    parser.add_argument(
        "--from-script",
        type=Path,
        default=None,
        help="Skip ingest/LLM and synthesize audio + RSS directly from an EpisodeScript JSON file.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Regenerate and overwrite today's episode even if it already exists in episodes.json.",
    )
    return parser.parse_args(argv)


def _ingest_items(
    args: argparse.Namespace,
    settings: AppSettings,
    lookback_hours: int,
) -> tuple[int, list[NewsletterItem]]:
    """Return (emails_received_count, parsed_clean_items)."""
    if args.input_html:
        html_body = args.input_html.read_text(encoding="utf-8")
        return 1, parse_tldr_html(html_body, subject=args.input_html.stem)

    if args.mock_emails:
        fixture = PROJECT_ROOT / "tests" / "fixtures" / "sample_tldr.html"
        logger.info("Using built-in mock TLDR email fixture: %s", fixture)
        return 1, parse_tldr_html(
            fixture.read_text(encoding="utf-8"),
            subject="TLDR AI Daily Briefing (Mock)",
            sender="dan@tldrnewsletter.com",
        )

    raw_emails = fetch_recent_tldr_emails(
        gmail_user=settings.gmail_user,
        gmail_app_password=settings.gmail_app_password,
        lookback_hours=lookback_hours,
        mailbox=settings.gmail_mailbox,
    )
    if not raw_emails:
        return 0, []
    return len(raw_emails), parse_tldr_emails(raw_emails)


def _print_and_save_dry_run(script: EpisodeScript, output_dir: Path) -> None:
    dry_dir = output_dir / "dry_run"
    dry_dir.mkdir(parents=True, exist_ok=True)

    json_path = dry_dir / f"{script.date}-{script.lang}-script.json"
    md_path = dry_dir / f"{script.date}-{script.lang}-script.md"

    json_path.write_text(script.model_dump_json(indent=2), encoding="utf-8")

    md_lines = [
        f"# {script.episode_title}",
        f"> Date: {script.date} | Language: {script.lang} | Turns: {len(script.turns)}",
        "",
        "## Dialogue",
        "",
    ]
    for i, turn in enumerate(script.turns, start=1):
        md_lines.append(
            f"{i:02d}. **[{turn.speaker}]** _(style: {turn.style} | pause: {turn.pause_after_ms}ms | topic: {turn.topic_index})_: {turn.text}"
        )
    md_lines.extend(["", "---", "", "## Show Notes", "", script.show_notes_markdown])
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    print("\n" + "=" * 72)
    print(f"DRY RUN — {script.episode_title} ({script.date}, {script.lang})")
    print("=" * 72)
    for turn in script.turns:
        print(f"[{turn.speaker}] ({turn.style}, pause={turn.pause_after_ms}ms): {turn.text}")
    print("\n--- SHOW NOTES ---")
    print(script.show_notes_markdown)
    print("=" * 72)
    print(f"Saved JSON script : {json_path}")
    print(f"Saved Markdown    : {md_path}\n")


def _file_short_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()[:8]


def run_pipeline(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    settings = AppSettings.from_env()
    interests = load_interests(settings.interests_path)

    lang: Literal["zh", "en"] = args.lang or settings.default_lang
    tts_mode: Literal["auto", "gemini", "edge"] = args.tts or settings.tts_provider
    lookback_hours = args.hours if args.hours is not None else settings.lookback_hours
    episode_date = datetime.now(CST).strftime("%Y-%m-%d")

    needs_gmail = not (args.from_script or args.mock_emails or args.input_html)
    needs_llm = not bool(args.from_script)

    # Fail fast before making any IMAP / LLM / TTS calls
    settings.validate_for_run(
        dry_run=args.dry_run,
        needs_gmail=needs_gmail,
        needs_llm=needs_llm,
        tts_mode=tts_mode,
    )
    if not args.dry_run:
        ensure_ffmpeg_available()

    if not args.dry_run and not args.from_script and not args.force:
        if episode_exists_for_slot(
            settings.public_dir,
            episode_date,
            lang,
            manifest_path=settings.manifest_path,
        ):
            logger.info(
                "Episode for %s (%s) already published; skipping redundant scheduled run (pass --force to regenerate).",
                episode_date,
                lang,
            )
            return 0

    # 1. Obtain EpisodeScript (either load from file or run Ingest + Editorial)
    if args.from_script:
        logger.info("Loading existing script from %s", args.from_script)
        script = EpisodeScript.model_validate_json(args.from_script.read_text(encoding="utf-8"))
        lang = script.lang
        episode_date = script.date
    else:
        email_count, items = _ingest_items(args, settings, lookback_hours)
        if email_count == 0:
            logger.info(
                "No TLDR emails arrived in the last %dh (e.g., weekend). Exiting cleanly.",
                lookback_hours,
            )
            return 0
        if not items:
            logger.error(
                "Received %d TLDR email(s) but extracted 0 articles! "
                "The TLDR HTML template may have changed; failing so CI alerts you.",
                email_count,
            )
            return 1

        curated = curate_items(
            items=items,
            interests=interests,
            api_key=settings.gemini_api_key,
            model=settings.gemini_text_model,
        )
        if not curated:
            logger.error(
                "Extracted %d article(s), but 0 survived block_keywords filtering.",
                len(items),
            )
            return 1

        script = generate_episode_script(
            curated_items=curated,
            interests=interests,
            lang=lang,
            episode_date=episode_date,
            api_key=settings.gemini_api_key,
            model=settings.gemini_text_model,
        )

    # 2. Dry-run stops here before TTS & publishing
    if args.dry_run:
        _print_and_save_dry_run(script, settings.output_dir)
        return 0

    # 3. Synthesize speech (Gemini primary -> Edge-TTS fallback) & master to -16 LUFS MP3
    provider = create_tts_provider(tts_mode, settings, interests)

    with tempfile.TemporaryDirectory(prefix="tldr_podcast_", ignore_cleanup_errors=True) as tmp_dir:
        work_dir = Path(tmp_dir)
        raw_wav = provider.synthesize(script, work_dir)
        staged_mp3 = work_dir / "mastered.mp3"
        duration_sec, file_size_bytes = master_to_mp3(
            input_wav=raw_wav,
            output_mp3=staged_mp3,
            bitrate=settings.audio_bitrate,
            channels=settings.audio_channels,
            target_lufs=settings.loudnorm_target_lufs,
        )
        content_hash = _file_short_hash(staged_mp3)
        audio_rel_path = f"audio/{script.date}-{script.lang}-{content_hash}.mp3"
        output_mp3 = settings.public_dir / audio_rel_path
        output_mp3.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staged_mp3), str(output_mp3))

    used_engine = (
        provider.last_used_engine
        if isinstance(provider, AutoFallbackTTSProvider)
        else provider.name
    )

    # 4. Update episode manifest, prune >21 days old audio, ensure cover art, rebuild RSS 2.0
    record = EpisodeRecord(
        guid=f"tldr-daily-{script.date}-{script.lang}-{content_hash}",
        date=script.date,
        lang=script.lang,
        title=f"{script.date} | {script.episode_title}",
        summary=script.episode_summary,
        show_notes_html=script.show_notes_html,
        audio_filename=audio_rel_path,
        duration_seconds=duration_sec,
        file_size_bytes=file_size_bytes,
        pub_date_rfc2822=format_datetime(datetime.now(timezone.utc)),
        tts_engine=used_engine,
    )

    active_episodes = upsert_and_prune_episodes(
        public_dir=settings.public_dir,
        new_episode=record,
        retention_days=settings.retention_days,
        manifest_path=settings.manifest_path,
    )
    ensure_cover_art(
        assets_dir=settings.assets_dir,
        public_dir=settings.public_dir,
        title=settings.podcast_title,
    )
    feed_path = build_rss_feed(
        episodes=active_episodes,
        settings=settings,
        public_dir=settings.public_dir,
    )

    logger.info(
        "Done! Episode '%s' published (%ds, %.2f MB, engine=%s). Feed: %s",
        record.title,
        duration_sec,
        file_size_bytes / (1024 * 1024),
        used_engine,
        feed_path,
    )
    return 0


def main() -> None:
    sys.exit(run_pipeline())


if __name__ == "__main__":
    main()
