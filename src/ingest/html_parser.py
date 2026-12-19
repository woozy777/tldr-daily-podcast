from __future__ import annotations

import logging
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup, Tag

from src.models import NewsletterItem, RawEmail

logger = logging.getLogger(__name__)

# Patterns indicating sponsored content
SPONSOR_TITLE_RE = re.compile(
    r"(\(\s*sponsor(?:ed)?\s*\)|\[\s*sponsor(?:ed)?\s*\]|\bsponsored\b)",
    re.IGNORECASE,
)
SPONSOR_URL_RE = re.compile(
    r"(?:primary-cta|secondary-cta|tldr-[a-z0-9-]+-cta\d*|[?&]utm_medium=sponsor|tldr-sponsor|/sponsor(?:ed)?(?:[/?#]|$))",
    re.IGNORECASE,
)
# Short promotional CTA button links commonly embedded inside TLDR top sponsor cards
CTA_LINK_TEXT_RE = re.compile(
    r"^(?:try\s+.+\s+free|get\s+started|start\s+(?:your\s+)?free|book\s+a\s+demo|watch\s+(?:the\s+)?demo|"
    r"read\s+the\s+launch\s+post|claim\s+(?:your|the)\b|download\s+(?:now|free|the\s+guide)|"
    r"sign\s+up\s+free|request\s+(?:a\s+)?(?:demo|access)|learn\s+more|see\s+how\s+it\s+works)\b",
    re.IGNORECASE,
)
# Only match sponsor banner headers at the start of a banner/block, not prose like "Apple, together with Google"
SPONSOR_BANNER_RE = re.compile(
    r"^\s*(?:together\s+with|presented\s+by|in\s+partnership\s+with)\b",
    re.IGNORECASE,
)

# Strictly newsletter-footer phrases (avoid generic prose words like "privacy policy" or "hiring?")
FOOTER_SIGNALS = (
    "unsubscribe",
    "manage your subscriptions",
    "update your email preferences",
    "refer a friend",
    "track your referrals",
    "want to advertise",
    "advertise with us",
    "sign up here",
    "view online",
    "read online",
    "tldr.tech/tech",
)

FOOTER_URL_PATTERNS = (
    "unsubscribe",
    "tldr.tech/signup",
    "tldr.tech/preferences",
    "refer.tldr.tech",
    "advertise.tldr.tech",
    "email-preferences",
    "manage-preferences",
    "mailto:",
)

# Read-time or content-type parenthetical suffix, e.g. "(3 minute read)", "(GitHub Repo)", "(Website)"
READ_TIME_RE = re.compile(
    r"\s*\(([^()]{0,25}(?:minute|min|read|repo|website|tool|paper|video|podcast|guide|blog|article|demo|thread)[^()]{0,20})\)\s*$",
    re.IGNORECASE,
)

# Tracking query params to strip from canonical URLs
TRACKING_QUERY_PREFIXES = ("utm_", "ref", "fbclid", "gclid", "mc_cid", "mc_eid")

# Known TLDR section heading keywords (helps recognize bold/emoji headings that aren't <h1>)
KNOWN_SECTION_HINTS = (
    "big tech",
    "startups",
    "headlines",
    "launches",
    "deep dives",
    "engineering",
    "research",
    "programming",
    "data science",
    "science",
    "futuristic",
    "miscellaneous",
    "quick links",
    "opinions",
    "tutorials",
    "tools",
)


def _is_decomposed(node: object) -> bool:
    return bool(getattr(node, "decomposed", False)) or getattr(node, "parent", None) is None


def clean_tldr_url(raw_url: str) -> str:
    """Unwrap TLDR click-tracking redirect URLs and remove tracking query parameters."""
    url = raw_url.strip()
    if not url:
        return ""

    # Unwrap tracking.tldrnewsletter.com/CL0/<percent-encoded-url>/...
    parsed = urlparse(url)
    if "tracking.tldrnewsletter.com" in parsed.netloc.lower() and "/CL0/" in parsed.path:
        after_cl0 = parsed.path.split("/CL0/", 1)[1]
        encoded_target = after_cl0.split("/", 1)[0]
        candidate = unquote(encoded_target)
        if candidate.startswith(("http://", "https://")):
            url = candidate
            parsed = urlparse(url)

    # Strip tracking query params
    if parsed.query:
        kept = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith(TRACKING_QUERY_PREFIXES)
        ]
        url = urlunparse(parsed._replace(query=urlencode(kept)))

    return url


def _detect_edition(subject: str, sender: str) -> str:
    combined = f"{sender} {subject}".lower()
    for label in (
        "TLDR AI",
        "TLDR DevOps",
        "TLDR Web Dev",
        "TLDR InfoSec",
        "TLDR Founders",
        "TLDR Product",
        "TLDR Design",
        "TLDR Data",
        "TLDR Crypto",
        "TLDR Marketing",
    ):
        if label.lower() in combined:
            return label
    return "TLDR"


def _is_tracking_pixel(img: Tag) -> bool:
    width = str(img.get("width", "")).strip()
    height = str(img.get("height", "")).strip()
    src = str(img.get("src", "")).lower()
    if width in ("0", "1", "1px") or height in ("0", "1", "1px"):
        return True
    if any(tok in src for tok in ("open?", "pixel", "tracking", "beacon", "/o/")):
        return True
    return False


def _normalize_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _remove_noise_elements(soup: BeautifulSoup) -> None:
    """Strip scripts, styles, tracking pixels, sponsor banner blocks, and footers safely."""
    for tag in list(soup.find_all(["script", "style", "noscript", "head"])):
        if not _is_decomposed(tag):
            tag.decompose()

    for img in list(soup.find_all("img")):
        if not _is_decomposed(img) and _is_tracking_pixel(img):
            img.decompose()

    # Remove 'Together with' / 'Presented by' / 'In partnership with' sponsor banners only
    # when the banner cue appears at the start of an innermost short header element (no links inside).
    for tag in list(soup.find_all(["div", "p", "span", "h1", "h2", "h3", "h4", "strong"])):
        if _is_decomposed(tag):
            continue
        if tag.find("a") or tag.find("table"):
            continue
        text = _normalize_whitespace(tag.get_text(" ", strip=True))
        if not text or len(text) > 90:
            continue
        if not SPONSOR_BANNER_RE.match(text):
            continue

        # Walk up ONLY to the enclosing card (div / td / tr / section) — never a multi-row table
        container = tag.find_parent(["div", "section", "td", "tr"]) or tag
        if not _is_decomposed(container):
            # In real TLDR emails, "Together with X" is often in one <tr> while the sponsor
            # headline & CTA buttons live in the immediately following sibling <tr>.
            next_tr = None
            banner_tr = container if container.name == "tr" else container.find_parent("tr")
            if banner_tr is not None and not _is_decomposed(banner_tr):
                cand = banner_tr.find_next_sibling("tr")
                if cand is not None and not _is_decomposed(cand):
                    cand_links = cand.find_all("a")
                    if 1 <= len(cand_links) <= 4:
                        if any(
                            SPONSOR_URL_RE.search(str(a.get("href") or ""))
                            or SPONSOR_URL_RE.search(clean_tldr_url(str(a.get("href") or "")))
                            or SPONSOR_TITLE_RE.search(a.get_text(" ", strip=True))
                            or CTA_LINK_TEXT_RE.match(_normalize_whitespace(a.get_text(" ", strip=True)))
                            for a in cand_links
                        ):
                            next_tr = cand

            container_text = _normalize_whitespace(container.get_text(" ", strip=True))
            nested_rows = container.find_all("tr")
            article_links = container.find_all("a")
            if len(container_text) < 1200 and len(article_links) <= 4 and len(nested_rows) <= 1:
                container.decompose()
            else:
                tag.decompose()

            if next_tr is not None and not _is_decomposed(next_tr):
                next_tr.decompose()

    # Remove footer blocks containing explicit unsubscribe / referral / advertise prompts
    for container in list(soup.find_all(["table", "div", "footer", "p"])):
        if _is_decomposed(container):
            continue
        text = container.get_text(" ", strip=True).lower()
        if not text or len(text) >= 650:
            continue
        if any(sig in text for sig in FOOTER_SIGNALS):
            links = container.find_all("a")
            if links and len(links) <= 10:
                container.decompose()


def _is_footer_or_nav_link(title: str, url: str) -> bool:
    low_title = title.lower()
    low_url = url.lower()
    if any(sig in low_title for sig in FOOTER_SIGNALS):
        return True
    if any(bad in low_url for bad in FOOTER_URL_PATTERNS):
        return True
    return False


def _extract_category_if_heading(tag: Tag) -> str | None:
    """Detect TLDR section headings (both <h1>-<h6> and standalone bold/emoji category headers)."""
    text = _normalize_whitespace(tag.get_text(" ", strip=True))
    if not text or len(text) > 70 or len(text) < 3:
        return None
    if tag.find("a") or tag.find_parent("a"):
        return None
    if SPONSOR_BANNER_RE.match(text) or SPONSOR_TITLE_RE.search(text):
        return None
    if tag.name in ("h1", "h2", "h3", "h6"):
        return text
    if tag.name == "strong":
        low = text.lower()
        if any(hint in low for hint in KNOWN_SECTION_HINTS):
            # Ensure it's a standalone heading, not a bold word inside a summary paragraph
            parent = tag.parent
            if parent is not None:
                parent_text = _normalize_whitespace(parent.get_text(" ", strip=True))
                if len(parent_text) <= len(text) + 6:
                    return text
    return None


def _extract_summary_for_link(link: Tag) -> str:
    """Find the summary paragraph associated with an article headline link."""
    block = link.find_parent(["div", "td", "li", "article"])
    if block is None:
        return ""

    link_text = _normalize_whitespace(link.get_text(" ", strip=True))

    # Case 1: summary lives in the same block after the link
    full_text = _normalize_whitespace(block.get_text(" ", strip=True))
    if link_text and full_text.startswith(link_text):
        remainder = full_text[len(link_text) :].strip(" :-—–\n\t")
        if len(remainder) >= 35:
            return remainder

    # Case 2: headline is wrapped in its own <p>/<div>/<span> and summary is in the next sibling
    holder = link.find_parent(["p", "div", "h2", "h3", "h4"]) or link
    sibling = holder.find_next_sibling(["div", "p", "span"])
    if sibling is not None and not sibling.find("a", recursive=True):
        sib_text = _normalize_whitespace(sibling.get_text(" ", strip=True))
        if len(sib_text) >= 35:
            return sib_text

    # Case 3: fallback to block text minus link text
    if link_text and link_text in full_text:
        remainder = full_text.replace(link_text, "", 1).strip(" :-—–\n\t")
        if len(remainder) >= 35:
            return remainder

    return ""


def parse_tldr_html(
    html_body: str,
    subject: str = "TLDR",
    sender: str = "dan@tldrnewsletter.com",
) -> list[NewsletterItem]:
    """Parse a TLDR HTML email into clean, non-sponsored NewsletterItem objects."""
    soup = BeautifulSoup(html_body, "lxml")
    _remove_noise_elements(soup)

    edition = _detect_edition(subject, sender)
    current_category = "Headlines"
    items: list[NewsletterItem] = []
    seen_urls: set[str] = set()
    seen_summaries: set[str] = set()

    for element in soup.find_all(["h1", "h2", "h3", "h6", "strong", "a"]):
        if _is_decomposed(element):
            continue

        if element.name != "a":
            cat = _extract_category_if_heading(element)
            if cat:
                current_category = cat
            continue

        href = str(element.get("href") or "").strip()
        if not href.startswith(("http://", "https://")):
            continue

        raw_title = _normalize_whitespace(element.get_text(" ", strip=True))
        if len(raw_title) < 10:
            continue

        # Drop sponsored items & CTA button links strictly
        if SPONSOR_TITLE_RE.search(raw_title) or CTA_LINK_TEXT_RE.match(raw_title):
            logger.debug("Dropped sponsored/CTA item: %s", raw_title)
            continue

        clean_url = clean_tldr_url(href)
        if not clean_url or _is_footer_or_nav_link(raw_title, clean_url):
            continue

        if SPONSOR_URL_RE.search(clean_url) or SPONSOR_URL_RE.search(href):
            logger.debug("Dropped sponsor CTA URL: %s", clean_url)
            continue

        if clean_url in seen_urls:
            continue

        # Check immediate enclosing block start for sponsor banner cue
        block = element.find_parent(["div", "td", "tr"])
        if block is not None and not _is_decomposed(block):
            block_preview = _normalize_whitespace(block.get_text(" ", strip=True))
            if SPONSOR_BANNER_RE.match(block_preview[:80]):
                logger.debug("Dropped sponsor banner item: %s", raw_title)
                continue

        summary = _extract_summary_for_link(element)
        if not summary:
            continue

        if SPONSOR_TITLE_RE.search(summary[:80]):
            logger.debug("Dropped sponsored summary item: %s", raw_title)
            continue

        # Deduplicate multiple links inside the same paragraph/block sharing identical summary text
        summary_sig = summary[:140].lower()
        if summary_sig in seen_summaries:
            logger.debug("Dropped duplicate-summary link: %s", raw_title)
            continue

        read_time = None
        rt_match = READ_TIME_RE.search(raw_title)
        if rt_match:
            read_time = rt_match.group(1).strip()
            title = raw_title[: rt_match.start()].strip()
        else:
            title = raw_title

        seen_urls.add(clean_url)
        seen_summaries.add(summary_sig)
        items.append(
            NewsletterItem(
                edition=edition,
                category=current_category,
                title=title,
                summary=summary,
                url=clean_url,
                read_time=read_time,
            )
        )

    logger.info("Extracted %d clean item(s) from '%s' (%s).", len(items), subject, edition)
    return items


def parse_tldr_emails(emails: list[RawEmail]) -> list[NewsletterItem]:
    """Parse multiple TLDR emails and deduplicate articles across editions by URL."""
    all_items: list[NewsletterItem] = []
    seen_urls: set[str] = set()

    for raw_email in emails:
        parsed = parse_tldr_html(
            html_body=raw_email.html_body,
            subject=raw_email.subject,
            sender=raw_email.sender,
        )
        for item in parsed:
            if item.url not in seen_urls:
                seen_urls.add(item.url)
                all_items.append(item)

    return all_items
