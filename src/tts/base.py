from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from src.models import DialogueTurn, EpisodeScript


class TTSError(RuntimeError):
    """Base error raised when TTS synthesis fails."""


class TTSQuotaExceededError(TTSError):
    """Raised when a TTS provider hits rate-limit / quota exhaustion (e.g. HTTP 429)."""


class TTSProvider(ABC):
    """Abstract base class for pluggable podcast TTS providers."""

    name: str = "base"

    @abstractmethod
    def synthesize(self, script: EpisodeScript, work_dir: Path) -> Path:
        """Synthesize an EpisodeScript into a single WAV file inside `work_dir`."""


def chunk_dialogue_turns(
    turns: list[DialogueTurn],
    lang: str = "zh",
    max_chars: int | None = None,
) -> list[list[DialogueTurn]]:
    """Group dialogue turns into safe multi-speaker chunks aligned on topic boundaries.

    Gemini 3.8 Flash TTS supports up to 8,192 input tokens and 16,384 output tokens.
    Keeping each chunk around ~1,150 CJK chars (or ~3,400 English chars) yields ~3.5-4.5 min
    of audio per call: safely within input/output token limits while keeping multi-speaker
    banter intact and reducing free-tier RPM usage on 15-20 min deep-dive episodes.
    """
    if not turns:
        return []

    budget = max_chars if max_chars is not None else (1150 if lang == "zh" else 3400)

    # First group contiguous turns sharing the same topic_index
    topic_groups: list[list[DialogueTurn]] = []
    for turn in turns:
        if not topic_groups or topic_groups[-1][0].topic_index != turn.topic_index:
            topic_groups.append([turn])
        else:
            topic_groups[-1].append(turn)

    def _group_len(group: list[DialogueTurn]) -> int:
        return sum(len(t.text) for t in group)

    chunks: list[list[DialogueTurn]] = []
    current_chunk: list[DialogueTurn] = []
    current_len = 0

    for group in topic_groups:
        g_len = _group_len(group)

        # If a single topic group itself exceeds the budget, flush current and split by turn
        if g_len > budget:
            if current_chunk:
                chunks.append(current_chunk)
                current_chunk = []
                current_len = 0

            sub_chunk: list[DialogueTurn] = []
            sub_len = 0
            for turn in group:
                t_len = len(turn.text)
                if sub_chunk and sub_len + t_len > budget:
                    chunks.append(sub_chunk)
                    sub_chunk = [turn]
                    sub_len = t_len
                else:
                    sub_chunk.append(turn)
                    sub_len += t_len
            if sub_chunk:
                chunks.append(sub_chunk)
            continue

        # Otherwise pack whole topic groups together up to budget
        if current_chunk and current_len + g_len > budget:
            chunks.append(current_chunk)
            current_chunk = list(group)
            current_len = g_len
        else:
            current_chunk.extend(group)
            current_len += g_len

    if current_chunk:
        chunks.append(current_chunk)

    return chunks
