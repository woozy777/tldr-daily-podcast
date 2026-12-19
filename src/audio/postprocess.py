from __future__ import annotations

import io
import json
import logging
import re
import shutil
import subprocess
from pathlib import Path

from pydub import AudioSegment

logger = logging.getLogger(__name__)

LOUDNORM_JSON_RE = re.compile(r"\{[^{}]*\"input_i\"[^{}]*\}", re.DOTALL)


def ensure_ffmpeg_available() -> str:
    """Verify ffmpeg is available on PATH (or via optional imageio-ffmpeg) before invoking TTS."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        try:
            import imageio_ffmpeg  # type: ignore[import-not-found]

            ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            ffmpeg_bin = None

    if not ffmpeg_bin:
        raise RuntimeError(
            "ffmpeg is required for audio post-processing (-16 LUFS) but was not found on PATH."
        )

    # Ensure pydub uses the resolved ffmpeg binary even when system PATH does not include it
    AudioSegment.converter = ffmpeg_bin
    return ffmpeg_bin


def load_audio_segment(audio_path: Path) -> AudioSegment:
    """Decode any audio file (MP3/WAV/OGG/AAC) to AudioSegment using ffmpeg only (no ffprobe needed)."""
    if audio_path.suffix.lower() == ".wav":
        try:
            return AudioSegment.from_wav(audio_path)
        except Exception:
            pass

    ffmpeg_bin = ensure_ffmpeg_available()
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(audio_path),
        "-f",
        "wav",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, check=True)
    return AudioSegment.from_wav(io.BytesIO(proc.stdout))


def _probe_duration_seconds(audio_path: Path) -> int:
    ffprobe_bin = shutil.which("ffprobe")
    if ffprobe_bin:
        cmd = [
            ffprobe_bin,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode == 0 and res.stdout.strip():
            try:
                return max(1, int(round(float(res.stdout.strip()))))
            except ValueError:
                pass

    seg = load_audio_segment(audio_path)
    return max(1, int(round(len(seg) / 1000.0)))


def _measure_loudness(
    ffmpeg_bin: str,
    input_wav: Path,
    target_lufs: float = -16.0,
) -> dict[str, str] | None:
    """Pass 1 of EBU R128 two-pass loudness normalization."""
    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-i",
        str(input_wav),
        "-af",
        f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:print_format=json",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        logger.warning("ffmpeg loudnorm pass 1 failed: %s", proc.stderr[-400:])
        return None

    match = LOUDNORM_JSON_RE.search(proc.stderr)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def master_to_mp3(
    input_wav: Path,
    output_mp3: Path,
    bitrate: str = "64k",
    channels: int = 1,
    sample_rate: int = 44100,
    target_lufs: float = -16.0,
) -> tuple[int, int]:
    """Apply EBU R128 loudness normalization (default -16 LUFS) and export commuter-friendly MP3.

    Returns:
        Tuple of (duration_seconds, file_size_bytes).
    """
    ffmpeg_bin = ensure_ffmpeg_available()
    output_mp3.parent.mkdir(parents=True, exist_ok=True)

    stats = _measure_loudness(ffmpeg_bin, input_wav, target_lufs=target_lufs)
    if stats and all(
        k in stats for k in ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    ):
        af_filter = (
            f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11:"
            f"measured_I={stats['input_i']}:"
            f"measured_TP={stats['input_tp']}:"
            f"measured_LRA={stats['input_lra']}:"
            f"measured_thresh={stats['input_thresh']}:"
            f"offset={stats['target_offset']}:"
            f"linear=true"
        )
        logger.info(
            "Applying two-pass %.1f LUFS loudnorm (measured_I=%s LUFS)...",
            target_lufs,
            stats["input_i"],
        )
    else:
        af_filter = f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11"
        logger.info("Applying single-pass %.1f LUFS loudnorm...", target_lufs)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(input_wav),
        "-af",
        af_filter,
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-c:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        str(output_mp3),
    ]
    subprocess.run(cmd, check=True)

    duration_seconds = _probe_duration_seconds(output_mp3)
    file_size_bytes = output_mp3.stat().st_size
    logger.info(
        "Exported mastered MP3: %s (%ds, %.2f MB, %s, %dch)",
        output_mp3.name,
        duration_seconds,
        file_size_bytes / (1024 * 1024),
        bitrate,
        channels,
    )
    return duration_seconds, file_size_bytes
