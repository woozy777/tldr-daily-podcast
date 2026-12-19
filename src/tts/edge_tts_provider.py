from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import edge_tts
from pydub import AudioSegment

from src.audio.postprocess import load_audio_segment
from src.config import InterestsConfig
from src.models import DialogueTurn, EpisodeScript
from src.tts.base import TTSError, TTSProvider

logger = logging.getLogger(__name__)

DEFAULT_EDGE_VOICES = {
    "zh": {
        "host_a": "zh-CN-XiaoxiaoNeural",
        "host_b": "zh-CN-YunxiNeural",
    },
    "en": {
        "host_a": "en-US-AvaMultilingualNeural",
        "host_b": "en-US-AndrewMultilingualNeural",
    },
}


class EdgeTTSProvider(TTSProvider):
    """Zero-cost, unlimited fallback TTS provider backed by Microsoft Edge TTS."""

    name = "edge-tts"

    def __init__(
        self,
        interests: InterestsConfig,
        concurrency: int = 4,
        max_retries: int = 3,
    ) -> None:
        self.interests = interests
        self.concurrency = max(1, concurrency)
        self.max_retries = max_retries

    def _resolve_voice(self, lang: str, speaker: str) -> str:
        pair = self.interests.hosts.get(lang)
        if pair:
            if speaker == "host_a" and pair.host_a.edge_voice:
                return pair.host_a.edge_voice
            if speaker == "host_b" and pair.host_b.edge_voice:
                return pair.host_b.edge_voice
        lang_defaults = DEFAULT_EDGE_VOICES.get(lang, DEFAULT_EDGE_VOICES["en"])
        return lang_defaults.get(speaker, lang_defaults["host_a"])

    async def _synthesize_single_turn(
        self,
        sem: asyncio.Semaphore,
        idx: int,
        turn: DialogueTurn,
        voice: str,
        out_path: Path,
    ) -> None:
        async with sem:
            last_err: Exception | None = None
            for attempt in range(self.max_retries):
                try:
                    comm = edge_tts.Communicate(text=turn.text, voice=voice)
                    await comm.save(str(out_path))
                    if out_path.exists() and out_path.stat().st_size > 0:
                        return
                except Exception as exc:
                    last_err = exc
                    backoff = 1.5 * (attempt + 1)
                    logger.warning(
                        "Edge-TTS turn %d failed (attempt %d/%d): %s. Retrying in %.1fs...",
                        idx,
                        attempt + 1,
                        self.max_retries,
                        exc,
                        backoff,
                    )
                    await asyncio.sleep(backoff)
            raise TTSError(f"Edge-TTS failed on turn {idx}: {last_err}") from last_err

    async def _synthesize_all_turns(
        self,
        script: EpisodeScript,
        turn_dir: Path,
    ) -> list[Path]:
        sem = asyncio.Semaphore(self.concurrency)
        tasks = []
        turn_paths: list[Path] = []

        for idx, turn in enumerate(script.turns):
            voice = self._resolve_voice(script.lang, turn.speaker)
            out_path = turn_dir / f"turn_{idx:03d}.mp3"
            turn_paths.append(out_path)
            tasks.append(self._synthesize_single_turn(sem, idx, turn, voice, out_path))

        await asyncio.gather(*tasks)
        return turn_paths

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        if not script.turns:
            raise TTSError("No dialogue turns to synthesize.")

        turn_dir = work_dir / "edge_turns"
        turn_dir.mkdir(parents=True, exist_ok=True)

        logger.info(
            "Synthesizing %d turns via Edge-TTS (%s)...",
            len(script.turns),
            script.lang,
        )
        turn_paths = asyncio.run(self._synthesize_all_turns(script, turn_dir))

        combined = AudioSegment.empty()
        for idx, (turn, mp3_path) in enumerate(zip(script.turns, turn_paths)):
            seg = load_audio_segment(mp3_path)
            if len(seg) > 20:
                seg = seg.fade_in(5).fade_out(5)
            combined += seg
            if idx < len(script.turns) - 1:
                combined += AudioSegment.silent(duration=turn.pause_after_ms)

        output_wav = work_dir / "stitched_edge.wav"
        combined.export(output_wav, format="wav")
        return output_wav
