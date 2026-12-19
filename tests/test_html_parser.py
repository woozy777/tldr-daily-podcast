from __future__ import annotations

from pathlib import Path

from src.ingest.html_parser import clean_tldr_url, parse_tldr_html

FIXTURE_HTML = Path(__file__).parent / "fixtures" / "sample_tldr.html"


def test_clean_tldr_url_unwraps_tracking_and_strips_utm() -> None:
    raw = (
        "https://tracking.tldrnewsletter.com/CL0/"
        "https:%2F%2Ftechcrunch.com%2F2026%2F12%2F17%2Fopen-weights-agent-runtime"
        "%3Futm_source%3Dtldr%26utm_medium%3Demail%26id%3D42/1/xyz"
    )
    cleaned = clean_tldr_url(raw)
    assert cleaned == "https://techcrunch.com/2026/12/17/open-weights-agent-runtime?id=42"


def test_parse_tldr_html_removes_sponsors_and_footers() -> None:
    html = FIXTURE_HTML.read_text(encoding="utf-8")
    items = parse_tldr_html(html, subject="TLDR AI 2026-12-17", sender="dan@tldrnewsletter.com")

    assert len(items) == 5

    # Ensure no sponsored content leaked
    for item in items:
        assert "sponsor" not in item.title.lower()
        assert "acmecloud" not in item.title.lower()
        assert "authmagic" not in item.title.lower()
        assert "unsubscribe" not in item.title.lower()
        assert item.edition == "TLDR AI"

    # Verify categories & read_time extraction
    assert items[0].category == "Big Tech & Startups"
    assert items[0].read_time == "4 minute read"
    assert items[0].url == "https://techcrunch.com/2026/12/17/open-weights-agent-runtime"

    assert any(
        item.category == "Programming, Design & Data Science"
        and "FastTS" in item.title
        and item.read_time == "GitHub Repo"
        for item in items
    )
    assert all(len(item.summary) >= 35 for item in items)


def test_parse_tldr_html_does_not_false_positive_prose_or_privacy_articles() -> None:
    html = """
    <html><body>
      <table><tr><td><p><strong>🚀 Big Tech &amp; Startups</strong></p></td></tr>
        <tr><td>
          <div class="sponsor-card">
            <div>Presented by MegaCorp</div>
            <a href="https://megacorp.example.com/ad"><strong>Try MegaCorp Cloud</strong></a>
            <div>MegaCorp offers instant cloud scaling for modern enterprises worldwide.</div>
          </div>
        </td></tr>
        <tr><td>
          <div class="article">
            <a href="https://news.example.com/user-preferences-api"><strong>Apple, Together With Google, Ships Cross-Platform Passkey Sync (Website)</strong></a>
            <div>Apple, together with Google, published an open standard so teams can sync passkeys and update privacy policy disclosures cleanly across devices.</div>
          </div>
        </td></tr>
      </table>
    </body></html>
    """
    items = parse_tldr_html(html, subject="TLDR 2026-12-17")
    assert len(items) == 1
    assert items[0].category == "🚀 Big Tech & Startups"
    assert items[0].read_time == "Website"
    assert "Passkey Sync" in items[0].title
    assert "MegaCorp" not in items[0].title


def test_parse_tldr_html_blocks_wispr_flow_primary_cta_and_duplicate_summary() -> None:
    """Regression test for real Episode #1 leak: multi-row 'Together with' + primary-cta links."""
    html = """
    <html><body>
      <table>
        <tr>
          <td><div><strong>Together with Wispr Flow</strong></div></td>
        </tr>
        <tr>
          <td>
            <div class="sponsor-body">
              <a href="https://ref.wisprflow.ai/tldr-dec18-ai-primary-cta2?sp=n1gfaRXomPz8PhZZ9ftEZ-KI">
                <strong>Try Wispr Flow on Linux free</strong>
              </a>
              <div>Wispr Flow brings ultra-fast voice dictation directly into your Linux terminal and coding workflow.</div>
              <a href="https://ref.wisprflow.ai/tldr-dec18-ai-primary-cta3?sp=n1gfaRXomPz8PhZZ9ftEZ-KI">
                <strong>Read the launch post</strong>
              </a>
            </div>
          </td>
        </tr>
        <tr>
          <td><p><strong>🚀 Headlines &amp; Launches</strong></p></td>
        </tr>
        <tr>
          <td>
            <div class="article">
              <a href="https://mistral.ai/news/mistral-5/"><strong>Mistral 5 Nano and Flash (4 minute read)</strong></a>
              <div>Mistral and NVIDIA released Mistral 5 Nano and Flash, dramatically cutting inference costs for open-weights deployments.</div>
            </div>
          </td>
        </tr>
        <tr>
          <td>
            <div class="article-dup">
              <a href="https://mirror.example.com/mistral-5-summary"><strong>Mistral 5 Benchmark Mirror Copy</strong></a>
              <div>Mistral and NVIDIA released Mistral 5 Nano and Flash, dramatically cutting inference costs for open-weights deployments.</div>
            </div>
          </td>
        </tr>
        <tr>
          <td>
            <div class="article-cta-url">
              <a href="https://example.com/tldr-dec19-secondary-cta1"><strong>Check Out This New Platform Today</strong></a>
              <div>An unrelated promotional sponsor link with secondary-cta tracking in the URL path that should never leak.</div>
            </div>
          </td>
        </tr>
      </table>
    </body></html>
    """
    items = parse_tldr_html(html, subject="TLDR AI 2026-12-19")
    assert len(items) == 1
    assert "Mistral 5" in items[0].title
    assert items[0].url == "https://mistral.ai/news/mistral-5/"
    assert not any("wispr" in it.title.lower() or "cta" in it.url.lower() for it in items)
