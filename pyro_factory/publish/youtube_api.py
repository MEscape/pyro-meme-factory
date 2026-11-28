"""Official YouTube Data API v3 client: channel lookup, resumable Shorts upload, thumbnail upload, and video analytics.

Strictly respects YouTube Data API v3 semantics:
- Never claims an upload succeeded unless the API confirms with a valid video ID.
- Uses resumable upload (`uploadType=resumable`) with chunked PUT, progress callbacks, cancellation,
  308 Resume Incomplete support, and bounded exponential-backoff retry on transient 5xx/429/network errors.
"""

from __future__ import annotations

import logging
import mimetypes
import threading
import time
from pathlib import Path
from typing import Callable

import requests

from pyro_factory.publish.validation import (
    MAX_TAGS_TOTAL_CHARS,
    PRIVACY_STATUSES,
    parse_tags_input,
    trim_tags_to_limit,
    validate_upload_package,
)

log = logging.getLogger("pyro_factory")

API_BASE = "https://www.googleapis.com/youtube/v3"
UPLOAD_BASE = "https://www.googleapis.com/upload/youtube/v3"
CHUNK_SIZE = 4 * 1024 * 1024  # 4 MiB (must be a multiple of 256 KiB per YouTube resumable upload spec)
MAX_RETRIES = 4


class YouTubeApiError(Exception):
    """Structured YouTube Data API v3 failure."""

    def __init__(self, message: str, status_code: int = 0, reason: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


class UploadCancelled(Exception):
    """Raised when the user cancels an active upload."""


def _parse_api_error(resp) -> tuple[str, str]:
    try:
        data = resp.json()
        err = data.get("error") or {}
        msg = err.get("message") or str(data)
        errors = err.get("errors") or []
        reason = errors[0].get("reason", "") if errors and isinstance(errors[0], dict) else ""
        if reason == "quotaExceeded":
            msg = "YouTube API daily quota exceeded (standard upload costs 1600 units/video; quota resets at midnight Pacific Time)."
        elif reason == "uploadLimitExceeded":
            msg = "YouTube channel daily upload limit reached. Try again later."
        return str(msg)[:300], str(reason)
    except Exception:
        return (resp.text or f"HTTP {resp.status_code}")[:300], ""


def fetch_my_channel(access_token: str, session=None) -> dict:
    """Fetch the authorized user's primary YouTube channel profile & statistics."""
    sess = session or requests
    resp = sess.get(
        f"{API_BASE}/channels",
        params={"part": "snippet,statistics", "mine": "true"},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=20,
    )
    if not resp.ok:
        msg, reason = _parse_api_error(resp)
        raise YouTubeApiError(f"Could not fetch YouTube channel ({resp.status_code}): {msg}", resp.status_code, reason)
    items = (resp.json() or {}).get("items") or []
    if not items:
        raise YouTubeApiError("No YouTube channel is associated with this Google account. Create a YouTube channel first.")
    ch = items[0]
    sn = ch.get("snippet") or {}
    st = ch.get("statistics") or {}
    thumbs = sn.get("thumbnails") or {}
    thumb_url = (thumbs.get("default") or thumbs.get("medium") or {}).get("url") or ""
    return {
        "channel_id": ch["id"],
        "title": sn.get("title") or "YouTube Channel",
        "handle": sn.get("customUrl") or "",
        "thumbnail_url": thumb_url,
        "subscriber_count": int(st.get("subscriberCount") or 0),
        "video_count": int(st.get("videoCount") or 0),
        "view_count": int(st.get("viewCount") or 0),
    }


def upload_video(
    access_token: str,
    video_path: Path | str,
    *,
    title: str,
    description: str = "",
    tags: list[str] | str = (),
    category_id: str = "23",
    privacy_status: str = "private",
    publish_at: str = "",
    made_for_kids: bool = False,
    progress: Callable[[int, int, str], None] = lambda *_: None,
    cancel: threading.Event | None = None,
    session=None,
    chunk_size: int = CHUNK_SIZE,
) -> dict:
    """Upload a video to YouTube via official resumable upload API.

    Returns dict with `video_id`, `url` (YouTube Shorts URL), `watch_url`, `status`.
    Raises `YouTubeApiError` or `UploadCancelled` on any failure.
    """
    vp = Path(video_path)
    clean_tags = trim_tags_to_limit(parse_tags_input(tags), MAX_TAGS_TOTAL_CHARS)
    val = validate_upload_package(
        title=title,
        description=description,
        tags=clean_tags,
        category_id=category_id,
        privacy_status=privacy_status,
        publish_at=publish_at,
        video_path=vp,
    )
    if not val.ok:
        raise YouTubeApiError("Validation failed: " + " | ".join(val.errors))

    total_size = vp.stat().st_size
    mime = mimetypes.guess_type(vp.name)[0] or "video/mp4"
    sess = session or requests.Session()
    cancel = cancel or threading.Event()

    status_body: dict = {
        "privacyStatus": privacy_status if privacy_status in PRIVACY_STATUSES else "private",
        "selfDeclaredMadeForKids": bool(made_for_kids),
    }
    if publish_at:
        status_body["privacyStatus"] = "private"
        status_body["publishAt"] = publish_at

    snippet_body: dict = {
        "title": title.strip(),
        "description": description or "",
        "categoryId": str(category_id or "23"),
    }
    if clean_tags:
        snippet_body["tags"] = clean_tags

    progress(0, total_size, "Initializing YouTube upload session…")
    init_resp = sess.post(
        f"{UPLOAD_BASE}/videos",
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(total_size),
            "X-Upload-Content-Type": mime,
        },
        json={"snippet": snippet_body, "status": status_body},
        timeout=30,
    )
    if not init_resp.ok:
        msg, reason = _parse_api_error(init_resp)
        raise YouTubeApiError(f"Upload initialization failed ({init_resp.status_code}): {msg}", init_resp.status_code, reason)
    upload_uri = init_resp.headers.get("Location")
    if not upload_uri:
        raise YouTubeApiError("YouTube API did not return a resumable upload Location header.")

    offset = 0
    response_data = None
    with open(vp, "rb") as fh:
        while offset < total_size:
            if cancel.is_set():
                raise UploadCancelled("Upload cancelled by user.")
            fh.seek(offset)
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            end = offset + len(chunk) - 1
            headers = {
                "Authorization": f"Bearer {access_token}",
                "Content-Type": mime,
                "Content-Length": str(len(chunk)),
                "Content-Range": f"bytes {offset}-{end}/{total_size}",
            }
            resp = None
            for attempt in range(MAX_RETRIES):
                if cancel.is_set():
                    raise UploadCancelled("Upload cancelled by user.")
                try:
                    resp = sess.put(upload_uri, headers=headers, data=chunk, timeout=120)
                    if resp.status_code in (200, 201, 308):
                        break
                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES - 1:
                        time.sleep(min(2 ** attempt, 8))
                        continue
                    msg, reason = _parse_api_error(resp)
                    raise YouTubeApiError(f"Upload chunk failed ({resp.status_code}): {msg}", resp.status_code, reason)
                except requests.RequestException as e:
                    if attempt >= MAX_RETRIES - 1:
                        raise YouTubeApiError(f"Network error during upload: {e}") from e
                    time.sleep(min(2 ** attempt, 8))

            assert resp is not None
            if resp.status_code == 308:
                rng = resp.headers.get("Range") or ""
                if "-" in rng:
                    try:
                        offset = int(rng.rsplit("-", 1)[1]) + 1
                    except ValueError:
                        offset = end + 1
                else:
                    offset = end + 1
                progress(min(offset, total_size), total_size, f"Uploading… {offset / 1_048_576:.1f} / {total_size / 1_048_576:.1f} MB")
            elif resp.status_code in (200, 201):
                response_data = resp.json()
                offset = total_size
                progress(total_size, total_size, "Upload confirmed by YouTube!")
                break

    if not response_data or not response_data.get("id"):
        raise YouTubeApiError("YouTube upload ended without a confirmed video ID.")

    vid = str(response_data["id"])
    return {
        "video_id": vid,
        "url": f"https://youtube.com/shorts/{vid}",
        "watch_url": f"https://www.youtube.com/watch?v={vid}",
        "status": "scheduled" if publish_at else "published",
        "raw": response_data,
    }


def set_thumbnail(access_token: str, video_id: str, thumb_path: Path | str, session=None) -> bool:
    """Upload a custom thumbnail for a video via YouTube Data API v3 thumbnails.set."""
    tp = Path(thumb_path)
    if not tp.is_file():
        raise YouTubeApiError(f"Thumbnail file not found: {tp}")
    mime = mimetypes.guess_type(tp.name)[0] or "image/jpeg"
    sess = session or requests
    resp = sess.post(
        f"{UPLOAD_BASE}/thumbnails/set",
        params={"videoId": video_id, "uploadType": "media"},
        headers={"Authorization": f"Bearer {access_token}", "Content-Type": mime},
        data=tp.read_bytes(),
        timeout=60,
    )
    if not resp.ok:
        msg, reason = _parse_api_error(resp)
        raise YouTubeApiError(f"Thumbnail upload failed ({resp.status_code}): {msg}", resp.status_code, reason)
    return True


def fetch_video_statistics(access_token: str, video_ids: list[str], session=None) -> dict[str, dict]:
    """Fetch real views, likes, comments and status for up to 50 video IDs per request."""
    clean = [v.strip() for v in video_ids if v and v.strip()]
    if not clean:
        return {}
    sess = session or requests
    out: dict[str, dict] = {}
    for i in range(0, len(clean), 50):
        batch = clean[i : i + 50]
        resp = sess.get(
            f"{API_BASE}/videos",
            params={"part": "statistics,status,snippet", "id": ",".join(batch)},
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=25,
        )
        if not resp.ok:
            msg, reason = _parse_api_error(resp)
            raise YouTubeApiError(f"Analytics fetch failed ({resp.status_code}): {msg}", resp.status_code, reason)
        for item in (resp.json() or {}).get("items") or []:
            vid = item.get("id")
            if not vid:
                continue
            st = item.get("statistics") or {}
            status = item.get("status") or {}
            out[vid] = {
                "views": int(st.get("viewCount") or 0),
                "likes": int(st.get("likeCount") or 0),
                "comments": int(st.get("commentCount") or 0),
                "privacy_status": status.get("privacyStatus") or "",
                "upload_status": status.get("uploadStatus") or "",
            }
    return out
