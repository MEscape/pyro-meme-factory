"""Pure data helpers of the review window (no Qt): headline, filtering, sorting, number formatting."""

from __future__ import annotations

# "likely" (meme + maybe) is the default: videos the AI rejected and those with a very low score stay in the database (never deleted, so you can
# overrule the AI) but are out of the way in their own tabs.
VERDICT_FILTERS = [("likely", "Likely"), ("meme", "Meme"), ("maybe", "Maybe"), ("not_meme", "Not meme"), ("rejected_by_ai", "AI-rejected"),
                   ("other", "Other"), ("all", "All")]
LIKELY = ("meme", "maybe")
STATUS_FILTERS = [("open", "To review"), ("done", "Labelled"), ("all", "Everything")]
SORTS = [("score", "Score"), ("new", "Newest"), ("likes", "Likes"), ("views", "Views"), ("creator", "Creator")]
COMPONENT_ORDER = ["german", "fireworks", "meme", "insider", "humor", "text_overlay", "visual", "creator", "taste", "engagement"]


def group(v: dict) -> str:
    return v["auto_verdict"] if v["auto_verdict"] in ("meme", "maybe", "not_meme", "rejected_by_ai") else "other"


def human(n) -> str:
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M".replace(".0M", "M")
    return f"{n / 1000:.1f}K".replace(".0K", "K") if n >= 1000 else str(n)


def human_duration(sec) -> str:
    if not sec:
        return "—"
    s = int(sec)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def headline(v: dict) -> str:
    """The text a reviewer recognises the video by: AI-read overlay, else the OCR overlay lines, else the caption."""
    ai = " ".join(t.replace("\n", " ") for t in v.get("on_screen_text_ai") or []).strip()
    if ai:
        return ai
    ocr = " ".join(o["text"] for o in v.get("overlay", [])).strip()
    return ocr or (v.get("caption") or "").strip() or "(no text)"


def is_likely(v: dict) -> bool:
    """Worth reviewing: the algorithm says meme/maybe, or you called it a meme yourself (your word beats the algorithm)."""
    return group(v) in LIKELY or v["review"]["label"] == "meme"


def matches(v: dict, verdict: str, status: str, query: str, min_score: float) -> bool:
    if verdict == "likely":
        if not is_likely(v):
            return False
    elif verdict != "all" and group(v) != verdict:
        return False
    labelled = bool(v["review"]["label"])
    if (status == "open" and labelled) or (status == "done" and not labelled):
        return False
    if v["score"] < min_score:
        return False
    if query:
        hay = " ".join([v["creator"], v["caption"], headline(v), v["description"], v["joke"], v["id"]]).lower()
        return all(w in hay for w in query.lower().split())
    return True


def counts(videos: list[dict], status: str, query: str, min_score: float) -> dict[str, int]:
    """How many videos each verdict tab would show under the other filters (status, search, minimum score)."""
    out = {key: 0 for key, _t in VERDICT_FILTERS}
    for v in videos:
        if matches(v, "all", status, query, min_score):
            g = group(v)
            out[g] += 1
            out["likely"] += is_likely(v)
            out["all"] += 1
    return out


def sort_key(name: str):
    return {"score": lambda v: -v["score"], "new": lambda v: v["upload_date"] or "", "likes": lambda v: -(v["likes"] or 0),
            "views": lambda v: -(v["views"] or 0), "creator": lambda v: (v["creator"].lower(), -v["score"])}[name]


def select(videos: list[dict], verdict="all", status="all", query="", min_score=0.0, order="score") -> list[dict]:
    rows = [v for v in videos if matches(v, verdict, status, query, min_score)]
    rows.sort(key=sort_key(order), reverse=(order == "new"))
    return rows
