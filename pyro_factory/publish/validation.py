"""Strict YouTube Shorts & YouTube Data API v3 metadata validation and smart title/tag builders.

Enforces official YouTube API v3 constraints so uploads never fail with avoidable 400 errors:
- Title: required, <= 100 characters, no '<' or '>'
- Description: <= 5000 characters, no '<' or '>'
- Hashtags (in title + description): deduplicated, YouTube ignores all hashtags if > 15 total
- YouTube Tags (snippet.tags): comma-joined total <= 500 characters where multi-word tags count as quoted ("foo bar"),
  no '<' or '>' or commas, deduplicated case-insensitively
- Privacy / Scheduling: publishAt requires privacyStatus='private' and must be a future RFC 3339 timestamp
- Thumbnail: JPG / PNG / GIF, <= 2 MB
- Video file: exists, non-empty, Shorts aspect-ratio and duration advisory checks (<= 60s classic / <= 180s max Shorts)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

MAX_TITLE_CHARS = 100
WARN_TITLE_CHARS = 85
MAX_DESCRIPTION_CHARS = 5000
MAX_TAGS_TOTAL_CHARS = 500
MAX_SINGLE_TAG_CHARS = 100
MAX_HASHTAGS_POLICY = 15
RECOMMENDED_SHORTS_HASHTAGS = 5
MAX_THUMBNAIL_BYTES = 2 * 1024 * 1024  # 2 MB YouTube API limit
THUMBNAIL_EXTS = {".jpg", ".jpeg", ".png", ".gif"}
PRIVACY_STATUSES = ("private", "unlisted", "public")

YOUTUBE_CATEGORIES: list[tuple[str, str]] = [
    ("23", "Comedy"),
    ("24", "Entertainment"),
    ("22", "People & Blogs"),
    ("1", "Film & Animation"),
    ("10", "Music"),
    ("20", "Gaming"),
    ("26", "Howto & Style"),
    ("28", "Science & Technology"),
]
VALID_CATEGORY_IDS = {cid for cid, _ in YOUTUBE_CATEGORIES}

_HASHTAG_RE = re.compile(r"#([\w\u00c0-\u024f]+)", re.UNICODE)
_FORBIDDEN_CHARS_RE = re.compile(r"[<>]")


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    title_chars: int = 0
    description_chars: int = 0
    tags_chars: int = 0
    tag_count: int = 0
    hashtag_count: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


def sanitize_youtube_text(text: str) -> str:
    """Remove characters forbidden by YouTube Data API v3 ('<' and '>') and normalize whitespace."""
    return _FORBIDDEN_CHARS_RE.sub("", text or "").strip()


def normalize_hashtag(tag: str) -> str:
    """Return a clean hashtag starting with '#', stripped of spaces/punctuation, or '' if empty."""
    raw = (tag or "").strip().lstrip("#")
    cleaned = re.sub(r"[^\w\u00c0-\u024f]", "", raw, flags=re.UNICODE)
    return f"#{cleaned}" if cleaned else ""


def dedupe_hashtags(tags: list[str]) -> list[str]:
    """Normalize and deduplicate hashtags case-insensitively while preserving order."""
    seen: set[str] = set()
    out: list[str] = []
    for raw in tags:
        h = normalize_hashtag(raw)
        if not h:
            continue
        key = h.lower()
        if key not in seen:
            seen.add(key)
            out.append(h)
    return out


def extract_hashtags_unique(text: str) -> list[str]:
    """Extract unique '#tag' items from text (case-insensitive dedupe, order preserved)."""
    return dedupe_hashtags(_HASHTAG_RE.findall(text or ""))


def parse_tags_input(raw: str | list[str]) -> list[str]:
    """Parse comma/newline-separated YouTube tags (keywords), strip '#' and forbidden chars, deduplicate."""
    if isinstance(raw, str):
        items = re.split(r"[,\n;]+", raw)
    else:
        items = list(raw)
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        clean = _FORBIDDEN_CHARS_RE.sub("", str(item or "")).replace('"', "").replace(",", " ").strip().lstrip("#")
        clean = " ".join(clean.split())
        if not clean:
            continue
        if len(clean) > MAX_SINGLE_TAG_CHARS:
            clean = clean[:MAX_SINGLE_TAG_CHARS].strip()
        key = clean.lower()
        if key not in seen:
            seen.add(key)
            out.append(clean)
    return out


def youtube_tags_char_count(tags: list[str]) -> int:
    """Compute exact YouTube Data API v3 tag character length.

    YouTube joins tags with commas and wraps multi-word tags in double quotes when enforcing the 500-char ceiling.
    """
    parts = [f'"{t}"' if " " in t else t for t in tags if t]
    return len(",".join(parts))


def trim_tags_to_limit(tags: list[str], limit: int = MAX_TAGS_TOTAL_CHARS) -> list[str]:
    """Keep the highest-priority unique tags that fit strictly within YouTube's 500-char tag budget."""
    clean = parse_tags_input(tags)
    kept: list[str] = []
    for t in clean:
        candidate = kept + [t]
        if youtube_tags_char_count(candidate) <= limit:
            kept.append(t)
    return kept


def build_overlay_title(
    overlay_text: str,
    hashtags: list[str] | None = None,
    max_len: int = MAX_TITLE_CHARS,
    max_hashtags: int = 3,
    include_hashtags: bool = True,
) -> str:
    """Build a YouTube Shorts title from the meme's overlay text + optional hashtags, strictly <= max_len (100).

    - Cleans newlines, extra whitespace, and forbidden '<' '>'.
    - If `include_hashtags` is True, appends up to `max_hashtags` unique hashtags that fit cleanly.
    - If the overlay text is very long, trims cleanly at word boundaries with '…' so hashtags still fit (or fills max_len).
    """
    base = " ".join(sanitize_youtube_text(overlay_text).split())
    tags = dedupe_hashtags(hashtags or [])[:max_hashtags] if include_hashtags else []
    if not base and not tags:
        return ""
    if not tags:
        if len(base) <= max_len:
            return base
        return _truncate_word(base, max_len)
    if not base:
        chosen: list[str] = []
        for h in tags:
            trial = " ".join(chosen + [h])
            if len(trial) <= max_len:
                chosen.append(h)
        return " ".join(chosen)

    # First try fitting full base + as many hashtags as fit
    if len(base) <= max_len:
        cur = base
        added = 0
        for h in tags:
            if h.lower() in cur.lower():
                continue
            trial = f"{cur} {h}"
            if len(trial) <= max_len:
                cur = trial
                added += 1
        if added > 0:
            return cur
        # If base almost fills max_len and at least one hashtag is requested, reserve room for the first hashtag
        first = tags[0]
        if len(first) + 2 < max_len:
            budget = max_len - len(first) - 1
            if budget >= 20:
                return f"{_truncate_word(base, budget)} {first}"
        return base

    # Base itself exceeds max_len: reserve space for up to 2 short hashtags (if room >= 30 chars for text)
    tag_block = ""
    for h in tags[:2]:
        trial_block = f"{tag_block} {h}".strip()
        if max_len - len(trial_block) - 1 >= 35:
            tag_block = trial_block
    if tag_block:
        budget = max_len - len(tag_block) - 1
        return f"{_truncate_word(base, budget)} {tag_block}"
    return _truncate_word(base, max_len)


def _truncate_word(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    if max_len <= 1:
        return text[:max_len]
    cut = text[: max_len - 1].rstrip()
    if " " in cut and len(cut) > max_len * 0.5:
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{cut}…"


def append_hashtags_to_description(description: str, hashtags: list[str], max_hashtags: int = MAX_HASHTAGS_POLICY) -> str:
    """Append deduplicated hashtags to a description without exceeding max_hashtags or MAX_DESCRIPTION_CHARS."""
    existing = extract_hashtags_unique(description)
    existing_lower = {h.lower() for h in existing}
    to_add: list[str] = []
    for h in dedupe_hashtags(hashtags):
        if h.lower() not in existing_lower and len(existing) + len(to_add) < max_hashtags:
            to_add.append(h)
    if not to_add:
        return description
    block = " ".join(to_add)
    sep = "\n\n" if description.strip() else ""
    combined = f"{description.rstrip()}{sep}{block}"
    if len(combined) <= MAX_DESCRIPTION_CHARS:
        return combined
    # Trim added hashtags until description fits
    kept: list[str] = []
    base = description.rstrip()
    for h in to_add:
        trial = f"{base}{sep}{' '.join(kept + [h])}"
        if len(trial) <= MAX_DESCRIPTION_CHARS:
            kept.append(h)
    return f"{base}{sep}{' '.join(kept)}" if kept else base[:MAX_DESCRIPTION_CHARS]


def parse_publish_at(value: str) -> datetime | None:
    """Parse an ISO-8601 / RFC-3339 timestamp into an aware UTC datetime, or None if invalid."""
    raw = (value or "").strip()
    if not raw:
        return None
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc)


def format_publish_at(dt: datetime) -> str:
    """Format a datetime as YouTube Data API v3 RFC 3339 UTC string."""
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_upload_package(
    *,
    title: str,
    description: str = "",
    tags: list[str] | str = (),
    category_id: str = "23",
    privacy_status: str = "private",
    publish_at: str = "",
    video_path: Path | str | None = None,
    thumbnail_path: Path | str | None = None,
    width: int | None = None,
    height: int | None = None,
    duration_sec: float | None = None,
    now_utc: datetime | None = None,
) -> ValidationResult:
    """Validate every YouTube Data API v3 boundary before starting an upload."""
    res = ValidationResult()
    t = (title or "").strip()
    d = description or ""
    parsed_tags = parse_tags_input(tags)

    res.title_chars = len(t)
    res.description_chars = len(d)
    res.tags_chars = youtube_tags_char_count(parsed_tags)
    res.tag_count = len(parsed_tags)
    all_hashtags = dedupe_hashtags(extract_hashtags_unique(t) + extract_hashtags_unique(d))
    res.hashtag_count = len(all_hashtags)

    # Title rules
    if not t:
        res.errors.append("Title is required.")
    elif len(t) > MAX_TITLE_CHARS:
        res.errors.append(f"Title is {len(t)} characters (YouTube maximum is {MAX_TITLE_CHARS}).")
    elif len(t) >= WARN_TITLE_CHARS:
        res.warnings.append(f"Title is {len(t)}/{MAX_TITLE_CHARS} characters (may truncate on mobile Shorts feed).")
    if _FORBIDDEN_CHARS_RE.search(t):
        res.errors.append("Title cannot contain '<' or '>' characters (rejected by YouTube API).")

    # Description rules
    if len(d) > MAX_DESCRIPTION_CHARS:
        res.errors.append(f"Description is {len(d)} characters (YouTube maximum is {MAX_DESCRIPTION_CHARS}).")
    if _FORBIDDEN_CHARS_RE.search(d):
        res.errors.append("Description cannot contain '<' or '>' characters (rejected by YouTube API).")

    # Hashtag policy
    if res.hashtag_count > MAX_HASHTAGS_POLICY:
        res.errors.append(
            f"{res.hashtag_count} hashtags found across title & description — YouTube ignores ALL hashtags if more than {MAX_HASHTAGS_POLICY} are used."
        )
    elif res.hashtag_count > RECOMMENDED_SHORTS_HASHTAGS:
        res.warnings.append(f"{res.hashtag_count} hashtags used (3–{RECOMMENDED_SHORTS_HASHTAGS} is recommended for Shorts).")
    elif res.hashtag_count == 0:
        res.warnings.append("No #hashtags in title or description (adding #shorts + niche tags helps discovery).")

    # YouTube Tags (keywords) rules
    if res.tags_chars > MAX_TAGS_TOTAL_CHARS:
        res.errors.append(
            f"YouTube tags total {res.tags_chars} characters (YouTube maximum is {MAX_TAGS_TOTAL_CHARS}, including commas and quotes around multi-word tags)."
        )
    raw_list = re.split(r"[,\n;]+", tags) if isinstance(tags, str) else list(tags)
    for raw_tag in raw_list:
        s = str(raw_tag or "").strip()
        if not s:
            continue
        if _FORBIDDEN_CHARS_RE.search(s):
            res.errors.append(f"Tag '{s[:30]}' contains forbidden '<' or '>' characters.")
        if len(s) > MAX_SINGLE_TAG_CHARS:
            res.errors.append(f"Tag '{s[:30]}…' exceeds {MAX_SINGLE_TAG_CHARS} characters.")

    # Category & Privacy & Schedule
    if str(category_id) not in VALID_CATEGORY_IDS:
        res.warnings.append(f"Uncommon YouTube category ID '{category_id}'.")
    if privacy_status not in PRIVACY_STATUSES:
        res.errors.append(f"Invalid visibility '{privacy_status}'. Choose private, unlisted, or public.")
    if publish_at:
        dt = parse_publish_at(publish_at)
        ref = now_utc or datetime.now(timezone.utc)
        if dt is None:
            res.errors.append("Scheduled publish time is not a valid date/time.")
        elif dt <= ref:
            res.errors.append("Scheduled publish time must be in the future.")
        if privacy_status != "private":
            res.errors.append("Scheduled publishing requires visibility to be 'private' until the publish time.")

    # Video file checks
    if video_path is not None:
        vp = Path(video_path)
        if not vp.is_file():
            res.errors.append(f"Video file not found: {vp}")
        elif vp.stat().st_size == 0:
            res.errors.append("Video file is empty (0 bytes).")
    if width and height and width > height:
        res.warnings.append(f"Video is horizontal ({width}×{height}); YouTube Shorts require vertical (9:16) or square video.")
    if duration_sec is not None:
        if duration_sec > 180.0:
            res.warnings.append(f"Duration is {duration_sec:.1f}s — videos longer than 180s are uploaded as regular videos, not Shorts.")
        elif duration_sec > 60.0:
            res.warnings.append(f"Duration is {duration_sec:.1f}s (longer than classic 60s Short; supported up to 180s on YouTube Shorts).")

    # Thumbnail checks
    if thumbnail_path:
        tp = Path(thumbnail_path)
        if not tp.is_file():
            res.errors.append(f"Thumbnail file not found: {tp}")
        else:
            if tp.suffix.lower() not in THUMBNAIL_EXTS:
                res.errors.append(f"Thumbnail must be JPG, PNG, or GIF (got {tp.suffix or 'no extension'}).")
            if tp.stat().st_size > MAX_THUMBNAIL_BYTES:
                res.errors.append(f"Thumbnail is {tp.stat().st_size / 1_048_576:.2f} MB (YouTube maximum is 2 MB).")

    return res
