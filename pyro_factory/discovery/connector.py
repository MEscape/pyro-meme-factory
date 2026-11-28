"""TikTok access layer. Everything platform-specific lives here, behind BaseConnector.

If TikTok changes and this stops working, only this file needs replacing; the engine
treats any ConnectorError as a soft failure (circuit breaker + backoff) and keeps all
stored data intact. Only publicly accessible data is read; no login, no bypassing.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from pyro_factory.util import extract_hashtags

log = logging.getLogger("pyro_factory")


class ConnectorError(Exception):
    """Request failed (blocked, timeout, session problem...)."""


class NotSupported(ConnectorError):
    """This connector cannot perform the requested operation."""


def _i(v: Any) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def parse_item(d: Any) -> dict | None:
    """TikTok item dict -> normalised RawVideo dict (or None if unusable)."""
    if not isinstance(d, dict):
        return None
    a = d.get("author") or {}
    if isinstance(a, str):
        a = {"uniqueId": a}
    vid, user = str(d.get("id") or "").strip(), str(a.get("uniqueId") or "").strip()
    if not vid or not user:
        return None
    st = d.get("stats") or d.get("statsV2") or {}
    v = d.get("video") or {}
    caption = str(d.get("desc") or "")
    tags = [str(c.get("title")).lower() for c in (d.get("challenges") or []) if c.get("title")]
    tags += [str(t.get("hashtagName")).lower() for t in (d.get("textExtra") or []) if t.get("hashtagName")]
    tags += extract_hashtags(caption)
    return {
        "video_id": vid, "username": user.lower(), "nickname": str(a.get("nickname") or ""),
        "sec_uid": str(a.get("secUid") or ""), "user_id": str(a.get("id") or ""),
        "caption": caption, "hashtags": list(dict.fromkeys(tags)),
        "views": _i(st.get("playCount")), "likes": _i(st.get("diggCount")),
        "comments": _i(st.get("commentCount")), "shares": _i(st.get("shareCount")),
        "create_ts": float(_i(d.get("createTime"))), "duration": _i(v.get("duration")),
        "cover_url": str(v.get("cover") or v.get("originCover") or ""),
        "url": f"https://www.tiktok.com/@{user.lower()}/video/{vid}",
    }


class BaseConnector:
    name = "base"

    def open(self) -> None: ...
    def close(self) -> None: ...

    def search_keyword(self, keyword: str, count: int) -> list[dict]:
        raise NotSupported("keyword search not available")

    def hashtag_videos(self, tag: str, count: int) -> list[dict]:
        raise NotSupported

    def creator_videos(self, username: str, count: int) -> list[dict]:
        raise NotSupported

    def creator_profile(self, username: str) -> dict | None:
        return None


class NullConnector(BaseConnector):
    """Does nothing; lets every non-network command and a dry run work."""
    name = "null"

    def hashtag_videos(self, tag, count): return []
    def creator_videos(self, username, count): return []


async def _collect(agen, n: int) -> list[dict]:
    out = []
    async for v in agen:
        out.append(v.as_dict if hasattr(v, "as_dict") else v)
        if len(out) >= n:
            break
    return out


class TikTokApiConnector(BaseConnector):
    """Uses the community `TikTokApi` package (Playwright session). One session per cycle."""
    name = "tiktokapi"

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg["tiktok"]
        self.api: Any = None
        self.loop: asyncio.AbstractEventLoop | None = None

    def _run(self, coro, timeout: float | None = None):
        assert self.loop is not None
        return self.loop.run_until_complete(asyncio.wait_for(coro, timeout or self.cfg["request_timeout_sec"]))

    def open(self) -> None:
        try:
            from TikTokApi import TikTokApi
        except ImportError as e:
            raise ConnectorError("TikTokApi is not installed (pip install TikTokApi; playwright install chromium)") from e
        self.loop = asyncio.new_event_loop()
        self.api = TikTokApi()
        kw: dict[str, Any] = {"num_sessions": 1, "sleep_after": 3, "headless": self.cfg["headless"],
                              "browser": self.cfg["browser"]}
        token = os.environ.get(self.cfg.get("ms_token_env", "ms_token"))
        if token:
            kw["ms_tokens"] = [token]
        try:
            self._run(self.api.create_sessions(**kw), timeout=120)
        except Exception as e:
            self.close()
            raise ConnectorError(f"could not create TikTok session: {e}") from e

    def close(self) -> None:
        if self.api is not None and self.loop is not None:
            try:
                self._run(self.api.close_sessions(), 30)
                self._run(self.api.stop_playwright(), 30)
            except Exception:
                pass
        if self.loop is not None:
            self.loop.close()
        self.api = self.loop = None

    def _videos(self, agen_factory, n: int, what: str) -> list[dict]:
        try:
            items = self._run(_collect(agen_factory(), n), timeout=n * 3 + 30)
        except Exception as e:
            raise ConnectorError(f"{what} failed: {e}") from e
        return [p for p in (parse_item(i) for i in items) if p]

    def hashtag_videos(self, tag: str, count: int) -> list[dict]:
        return self._videos(lambda: self.api.hashtag(name=tag).videos(count=count), count, f"#{tag}")

    def creator_videos(self, username: str, count: int) -> list[dict]:
        return self._videos(lambda: self.api.user(username=username).videos(count=count), count, f"@{username}")

    def creator_profile(self, username: str) -> dict | None:
        try:
            info = self._run(self.api.user(username=username).info())
        except Exception as e:
            log.debug("profile @%s failed: %s", username, e)
            return None
        u, s = (info.get("userInfo") or {}).get("user") or {}, (info.get("userInfo") or {}).get("stats") or {}
        return {"nickname": u.get("nickname", ""), "bio": u.get("signature", ""), "sec_uid": u.get("secUid", ""),
                "user_id": str(u.get("id", "")), "followers": _i(s.get("followerCount"))}

    def search_keyword(self, keyword: str, count: int) -> list[dict]:
        """Free-text video search is the least reliable TikTok surface. Any failure is
        reported as NotSupported so the engine falls back to the keyword's hashtag form."""
        try:
            return self._videos(lambda: self.api.search.search_type(keyword, "item", count=count), count, keyword)
        except Exception as e:
            raise NotSupported(str(e)) from e


class YtDlpConnector(BaseConnector):
    """Public creator pages only, via yt-dlp metadata (no login, no cookies, no download). Hashtag pages and free-text
    search are not available through this route, so those raise NotSupported and the engine falls back / skips.
    Needs no Playwright, which makes it the easiest way to try discovery: `discover --creator NAME`."""
    name = "ytdlp"

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg

    def creator_videos(self, username: str, count: int) -> list[dict]:
        try:
            import yt_dlp
            opts = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist", "playlistend": count, "cachedir": False,
                    "socket_timeout": self.cfg["tiktok"]["request_timeout_sec"]}
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(f"https://www.tiktok.com/@{username}", download=False)
        except Exception as e:
            raise ConnectorError(f"@{username}: {str(e).splitlines()[-1][:200]}") from e
        out = []
        for e in (info or {}).get("entries") or []:
            vid = str(e.get("id") or "")
            if not vid:
                continue
            caption = str(e.get("description") or e.get("title") or "")
            out.append({"video_id": vid, "username": username.lower(), "nickname": "", "sec_uid": "", "user_id": "",
                        "caption": caption, "hashtags": extract_hashtags(caption), "views": _i(e.get("view_count")),
                        "likes": _i(e.get("like_count")), "comments": _i(e.get("comment_count")), "shares": _i(e.get("repost_count")),
                        "create_ts": float(_i(e.get("timestamp"))), "duration": _i(e.get("duration")), "cover_url": "",
                        "url": f"https://www.tiktok.com/@{username.lower()}/video/{vid}"})
        return out

    def creator_profile(self, username: str) -> dict | None:
        """Public profile page: the same JSON the web page embeds for any visitor."""
        try:
            import json
            import re
            import requests
            r = requests.get(f"https://www.tiktok.com/@{username}", timeout=30,
                             headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"})
            m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', r.text, re.S)
            ui = json.loads(m.group(1))["__DEFAULT_SCOPE__"]["webapp.user-detail"]["userInfo"]
            return {"nickname": ui["user"].get("nickname", ""), "bio": ui["user"].get("signature", ""), "sec_uid": ui["user"].get("secUid", ""),
                    "user_id": str(ui["user"].get("id", "")), "followers": _i(ui["stats"].get("followerCount"))}
        except Exception as e:
            log.debug("profile @%s failed: %s", username, e)
            return None


def make_connector(cfg: dict) -> BaseConnector:
    name = cfg["tiktok"]["connector"]
    if name == "null":
        return NullConnector()
    if name == "ytdlp":
        return YtDlpConnector(cfg)
    if name == "tiktokapi":
        return TikTokApiConnector(cfg)
    raise ValueError(f"unknown connector {name!r}")
