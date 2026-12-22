from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from src.models import EpisodeRecord

logger = logging.getLogger(__name__)

MANIFEST_FILENAME = "episodes.json"
CST = timezone(timedelta(hours=8))


def load_episodes(manifest_path: Path) -> list[EpisodeRecord]:
    """Load episode history manifest. Raises on corrupt JSON/schema to prevent accidental data loss."""
    if not manifest_path.exists():
        return []
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError(f"Expected JSON list in {manifest_path}, got {type(raw).__name__}.")
        return [EpisodeRecord.model_validate(item) for item in raw]
    except Exception as exc:
        raise RuntimeError(
            f"Refusing to overwrite episode history because {manifest_path} could not be parsed: {exc}"
        ) from exc


def save_episodes(manifest_path: Path, episodes: list[EpisodeRecord]) -> None:
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    payload = [ep.model_dump() for ep in episodes]
    manifest_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def episode_exists_for_slot(
    public_dir: Path,
    episode_date: str,
    lang: str,
    manifest_path: Path | None = None,
) -> bool:
    """Return True if an episode for (episode_date, lang) is already present in episodes.json."""
    resolved_manifest = manifest_path or (public_dir / MANIFEST_FILENAME)
    episodes = load_episodes(resolved_manifest)
    return any(ep.date == episode_date and ep.lang == lang for ep in episodes)


def upsert_and_prune_episodes(
    public_dir: Path,
    new_episode: EpisodeRecord,
    retention_days: int = 21,
    today: date | None = None,
    manifest_path: Path | None = None,
) -> list[EpisodeRecord]:
    """Upsert today's episode idempotently (by date+lang) and prune audio older than `retention_days`."""
    resolved_manifest = manifest_path or (public_dir / MANIFEST_FILENAME)
    audio_dir = public_dir / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    had_existing_manifest = resolved_manifest.exists()
    existing = load_episodes(resolved_manifest)

    # Idempotent upsert keyed by (date, lang) so re-running today replaces the prior audio & guid cleanly
    by_slot: dict[tuple[str, str], EpisodeRecord] = {}
    superseded_audio_paths: list[Path] = []
    for ep in existing:
        slot = (ep.date, ep.lang)
        by_slot[slot] = ep

    new_slot = (new_episode.date, new_episode.lang)
    previous_same_slot = by_slot.get(new_slot)
    if previous_same_slot and previous_same_slot.audio_filename != new_episode.audio_filename:
        superseded_audio_paths.append(public_dir / previous_same_slot.audio_filename)
    by_slot[new_slot] = new_episode

    ref_today = today or datetime.now(CST).date()
    cutoff = ref_today - timedelta(days=retention_days)

    active: list[EpisodeRecord] = []
    expired_audio_paths: list[Path] = []

    for ep in by_slot.values():
        try:
            ep_date = date.fromisoformat(ep.date)
        except ValueError:
            ep_date = ref_today

        # Never prune the episode we just generated in this run
        if ep.guid != new_episode.guid and ep_date < cutoff:
            expired_audio_paths.append(public_dir / ep.audio_filename)
            logger.info("Pruning expired episode %s (%s < %s).", ep.guid, ep.date, cutoff.isoformat())
        else:
            active.append(ep)

    # Sort newest first
    active.sort(key=lambda e: (e.date, e.guid), reverse=True)

    # Delete explicitly expired or same-day superseded audio files
    for old_path in [*expired_audio_paths, *superseded_audio_paths]:
        if old_path.exists():
            old_path.unlink()
            logger.info("Deleted expired/superseded audio file: %s", old_path.name)

    # Sweep orphaned MP3 files ONLY when a valid prior manifest existed, preventing accidental wipes
    if had_existing_manifest and active:
        active_filenames = {Path(ep.audio_filename).name for ep in active}
        for mp3_file in audio_dir.glob("*.mp3"):
            if mp3_file.name not in active_filenames:
                mp3_file.unlink()
                logger.info("Deleted orphaned audio file: %s", mp3_file.name)

    save_episodes(resolved_manifest, active)
    logger.info(
        "Active episodes in manifest: %d (retention window: %d days).",
        len(active),
        retention_days,
    )
    return active
