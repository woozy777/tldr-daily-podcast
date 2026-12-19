from __future__ import annotations

from pathlib import Path

from src.models import DialogueTurn, EpisodeScript
from src.tts.base import TTSProvider, TTSQuotaExceededError, chunk_dialogue_turns
from src.tts.factory import AutoFallbackTTSProvider
from src.tts.gemini_tts import decode_audio_segment


def test_chunk_dialogue_turns_respects_topic_boundaries_and_budget() -> None:
    turns = [
        DialogueTurn(speaker="host_a", text="A" * 200, topic_index=0),
        DialogueTurn(speaker="host_b", text="B" * 200, topic_index=1),
        DialogueTurn(speaker="host_a", text="C" * 250, topic_index=1),
        DialogueTurn(speaker="host_b", text="D" * 300, topic_index=2),
        DialogueTurn(speaker="host_a", text="E" * 150, topic_index=99),
    ]
    chunks = chunk_dialogue_turns(turns, lang="zh", max_chars=500)
    assert len(chunks) == 3
    assert [t.topic_index for t in chunks[0]] == [0]
    assert [t.topic_index for t in chunks[1]] == [1, 1]
    assert [t.topic_index for t in chunks[2]] == [2, 99]


def test_chunk_dialogue_turns_splits_oversized_single_topic() -> None:
    turns = [
        DialogueTurn(speaker="host_a", text="A" * 300, topic_index=1),
        DialogueTurn(speaker="host_b", text="B" * 300, topic_index=1),
        DialogueTurn(speaker="host_a", text="C" * 300, topic_index=1),
    ]
    chunks = chunk_dialogue_turns(turns, lang="zh", max_chars=500)
    assert len(chunks) == 3
    assert all(len(c) == 1 for c in chunks)


class _QuotaFailingPrimary(TTSProvider):
    name = "gemini:gemini-3.8-flash-tts"

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        raise TTSQuotaExceededError("HTTP 429 RESOURCE_EXHAUSTED")


class _UnexpectedCrashPrimary(TTSProvider):
    name = "gemini:gemini-3.8-flash-tts"

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        raise RuntimeError("CouldntDecodeError: unexpected raw PCM stream")


class _DummyFallback(TTSProvider):
    name = "edge-tts"

    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        out = work_dir / "fallback.wav"
        out.write_bytes(b"RIFF....WAVE")
        return out


def test_auto_fallback_switches_to_edge_on_quota_error(tmp_path: Path) -> None:
    script = EpisodeScript(
        date="2026-12-17",
        lang="zh",
        episode_title="Test",
        episode_summary="Summary",
        selected_items=[],
        turns=[DialogueTurn(speaker="host_a", text="Hello", topic_index=0)],
    )
    provider = AutoFallbackTTSProvider(
        primary=_QuotaFailingPrimary(),
        fallback=_DummyFallback(),
    )
    wav = provider.synthesize(script, tmp_path)
    assert wav.exists()
    assert provider.last_used_engine == "edge-tts"


def test_auto_fallback_switches_to_edge_on_unexpected_exception(tmp_path: Path) -> None:
    script = EpisodeScript(
        date="2026-12-17",
        lang="zh",
        episode_title="Test",
        episode_summary="Summary",
        selected_items=[],
        turns=[DialogueTurn(speaker="host_a", text="Hello", topic_index=0)],
    )
    provider = AutoFallbackTTSProvider(
        primary=_UnexpectedCrashPrimary(),
        fallback=_DummyFallback(),
    )
    wav = provider.synthesize(script, tmp_path)
    assert wav.exists()
    assert provider.last_used_engine == "edge-tts"


def test_decode_audio_segment_handles_headerless_pcm(tmp_path: Path) -> None:
    # 0.1s of 24kHz 16-bit mono silence = 2400 samples * 2 bytes = 4800 bytes
    raw_pcm = b"\x00\x00" * 2400
    chunk_path = tmp_path / "pcm_chunk.wav"
    seg = decode_audio_segment(raw_pcm, "audio/L16;rate=24000", chunk_path)
    assert chunk_path.exists()
    assert chunk_path.read_bytes().startswith(b"RIFF")
    assert 90 <= len(seg) <= 110
