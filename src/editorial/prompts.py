from __future__ import annotations

import json

from src.config import InterestsConfig
from src.models import CuratedItem, NewsletterItem


def build_curation_prompt(
    items: list[NewsletterItem],
    interests: InterestsConfig,
) -> str:
    min_count, max_count = interests.article_count
    candidates_payload = [
        {
            "index": idx,
            "edition": item.edition,
            "category": item.category,
            "title": item.title,
            "summary": item.summary[:280],
        }
        for idx, item in enumerate(items)
    ]

    return f"""You are the executive producer of a personal daily tech podcast.
Your job is to select the {min_count} to {max_count} most compelling, discussion-worthy tech stories from today's TLDR newsletter candidates.

### Listener Interest Weights (1-10 scale)
{json.dumps(interests.topics, ensure_ascii=False, indent=2)}

### Boost Keywords (bonus priority if genuinely relevant)
{json.dumps(interests.boost_keywords, ensure_ascii=False)}

### Selection Rules
1. Pick between {min_count} and {max_count} items (or fewer only if fewer candidates exist).
2. Prioritize high-weight topics, concrete engineering breakthroughs, surprising industry shifts, or actionable developer insights.
3. Encourage cross-edition diversity: when multiple TLDR editions (e.g., `TLDR AI`, `TLDR`, `TLDR DevOps`, `TLDR Web Dev`) are present, draw great stories across editions rather than picking everything from a single email.
4. Avoid picking multiple near-duplicate stories covering the exact same event, and never select ads or promotional CTAs.
5. For each picked item, write a crisp `selection_reason` and a specific `discussion_angle` (what makes it genuinely interesting or surprising to talk about on a podcast, e.g., tradeoffs, analogies, or "why this matters to builders").
6. Return ONLY valid JSON matching the required schema, referencing each item by its exact `index`.

### Candidate Articles
{json.dumps(candidates_payload, ensure_ascii=False, indent=2)}
"""


def build_script_prompt(
    curated_items: list[CuratedItem],
    interests: InterestsConfig,
    lang: str,
    episode_date: str,
) -> str:
    min_min, max_min = interests.target_duration_minutes
    host_pair = interests.hosts.get(lang)
    if host_pair:
        host_a_name = host_pair.host_a.name
        host_a_role = host_pair.host_a.role
        host_b_name = host_pair.host_b.name
        host_b_role = host_pair.host_b.role
    elif lang == "zh":
        host_a_name, host_a_role = "林深", "主讲人，有深度洞察、擅长类比"
        host_b_name, host_b_role = "阿澈", "搭档，自然插话追问、轻松吐槽与总结"
    else:
        host_a_name, host_a_role = "Maya", "Lead host, insightful analyst with sharp analogies"
        host_b_name, host_b_role = "Leo", "Co-host, curious engineer who asks why it matters"

    stories_payload = [
        {
            "topic_index": i + 1,
            "edition": c.item.edition,
            "category": c.item.category,
            "title": c.item.title,
            "summary": c.item.summary,
            "discussion_angle": c.discussion_angle,
        }
        for i, c in enumerate(curated_items)
    ]

    min_turns = max(24, len(curated_items) * 6)
    max_turns = max(38, len(curated_items) * 9)

    if lang == "zh":
        min_chars = min_min * 260
        max_chars = max_min * 285
        style_block = f"""### 播客风格与语言规范（中文科技对谈风）
- 参考《硅谷101》与《声动早咖啡》的自然双人对谈质感，像两位聪明、懂行的朋友早上喝着咖啡聊科技圈大事。
- **主播设定**：
  - `host_a`（{host_a_name}）：{host_a_role}
  - `host_b`（{host_b_name}）：{host_b_role}
- **地道口语要求**：
  - 专业术语自然保留英文（如 LLM、Agent、RAG、PostgreSQL、Benchmark、OpenAI、TypeScript、Rust），不要生硬翻译。
  - 多用短句、真实口语连接词和自然互动（如“诶等等”、“说白了就是”、“这就很有意思了”、“对，而且你想啊”、“哈哈确实”）。
  - {host_b_name} 要频繁自然插话、追问“这跟我们平时开发/生活到底有啥关系”、偶尔轻松吐槽，并在结尾做轻快收尾总结。
  - **深度展开**：务必把入选的每一条新闻都聊透——交代背景、讲清楚核心技术点或生动的日常类比、讨论对开发者/普通用户的实际影响与取舍，配合自然的追问与互动，不要一句话带过。
- **绝对禁令（违反即不合格）**：
  - 严禁播音腔或新闻联播腔（禁止“各位听众朋友们大家好，欢迎收听本期节目”）。
  - 严禁“第一条新闻、第二条新闻、第三条……”或“一、二、三”汇报体，话题之间用自然承接过渡。
  - 严禁念出任何网址、URL、链接或域名（如 http、https、.com、github.com 等）；提到延伸阅读时只需自然说“原文链接我们放在 Show Notes 里了”。
  - 严禁在 `text` 中出现 Markdown 符号（`**`、`#`、`- `、反引号等）或舞台动作括号（如“（笑）”）。
- **字数与时长控制**：目标播客时长 **{min_min}~{max_min} 分钟**，全部对话总计控制在 **{min_chars:,} ~ {max_chars:,} 中文字**左右（约 **{min_turns} ~ {max_turns} 轮对话**）。请确保每一条入选新闻都有充足的展开篇幅，达到目标时长。
"""
    else:
        min_words = min_min * 150
        max_words = max_min * 165
        style_block = f"""### Podcast Style & Language Rules (Authentic US Tech Banter)
- Channel the relaxed, smart, conversational energy of top US tech podcasts (like *Hard Fork* or *Syntax*): two sharp friends unpacking today's tech news over morning coffee.
- **Hosts**:
  - `host_a` ({host_a_name}): {host_a_role}
  - `host_b` ({host_b_name}): {host_b_role}
- **Natural Spoken Dialogue**:
  - Use crisp sentences, contractions, and real conversational back-and-forth ("Wait, hold on—", "Okay, so what does that actually mean for us?", "Right, and here's the wild part...").
  - Use vivid real-world analogies instead of reading press-release jargon verbatim.
  - {host_b_name} should challenge assumptions, ask "why should a regular developer care?", add dry humor, and land a punchy takeaway at the end.
  - **Substantive Depth**: Unpack EVERY curated story thoroughly — context, concrete technical insight or analogy, tradeoffs, and practical developer/user impact — with real back-and-forth banter rather than rushing through summaries.
- **Strict Prohibitions**:
  - NO stiff radio-anchor intros ("Good morning listeners and welcome to today's broadcast").
  - NO numbered list transitions ("First story...", "Second...", "Third..."). Segue organically between topics.
  - NEVER speak any URL, link, or domain path (no http, https, www, .com, etc.). If referencing the source, simply say "we'll drop the link in the show notes."
  - NO Markdown formatting (`**`, `#`, backticks) or bracketed stage directions inside `text`.
- **Length Budget**: Target **{min_min}–{max_min} minutes** of audio (~**{min_words:,} to {max_words:,} English words** total across ~**{min_turns}–{max_turns} turns**). Make sure every curated story gets full, engaging coverage so the episode hits the target duration.
"""

    return f"""You are an award-winning tech podcast writer.
Write a complete two-host conversational podcast script for **{episode_date}** covering the curated stories below.

{style_block}

### Structured Output Rules
- `episode_title`: Catchy, concise episode title (no date prefix needed; we format date separately if desired).
- `episode_summary`: 2–3 sentence engaging summary of today's episode in `{lang}`.
- `turns`: Ordered list of dialogue turns:
  - `speaker`: `"host_a"` or `"host_b"`
  - `text`: Pure spoken dialogue text for that turn.
  - `style`: Concise **English** vocal acting cue for TTS (e.g., `"warm and upbeat"`, `"curious, slightly surprised"`, `"thoughtful and analytical"`, `"playful, lightly amused"`). Always write `style` in English even when the script is in Chinese.
  - `pause_after_ms`: Integer between 200 and 900 (`220-350` for snappy banter, `450-750` when switching topics).
  - `topic_index`: Use `0` for the opening hook, `1`..`{len(curated_items)}` matching each story's `topic_index` below, and `99` for the closing wrap-up.

### Curated Stories to Cover
{json.dumps(stories_payload, ensure_ascii=False, indent=2)}
"""
