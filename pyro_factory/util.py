"""Small shared helpers: time, text normalisation, URL normalisation, logging, single-instance lock."""

from __future__ import annotations

import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlparse

_HASHTAG = re.compile(r"#([\wäöüÄÖÜß]+)", re.UNICODE)
_MENTION = re.compile(r"@([A-Za-z0-9_.]{2,30})")
_TT_VIDEO = re.compile(r"tiktok\.com/@([^/?#]+)/video/(\d+)", re.I)


def iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts, timezone.utc) if ts is not None else datetime.now(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_in(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm_kw(s: str) -> str:
    return re.sub(r"\s+", " ", s.strip().lower())


def norm_tag(s: str) -> str:
    return re.sub(r"[^\wäöüß]", "", s.strip().lstrip("#").lower(), flags=re.UNICODE)


def extract_hashtags(text: str) -> list[str]:
    return list(dict.fromkeys(norm_tag(m) for m in _HASHTAG.findall(text or "")))


def extract_mentions(text: str) -> list[str]:
    return list(dict.fromkeys(m.lower().rstrip(".") for m in _MENTION.findall(text or "")))


def strip_accents_lower(s: str) -> str:
    """Lowercase + fold umlauts to ae/oe/ue so 'böller' == 'boeller' == 'boller'-ish matching works."""
    s = (s or "").lower().replace("ß", "ss").replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def squash(s: str) -> str:
    """Comparison key for OCR text: folded, only letters/digits. OCR often drops spaces, so spaces are removed."""
    return re.sub(r"[^a-z0-9]", "", strip_accents_lower(s))


def normalize_url(url: str) -> str:
    """Canonical form used for duplicate prevention. TikTok video URLs reduce to
    https://www.tiktok.com/@user/video/ID ; anything else loses query + fragment + trailing slash."""
    url = (url or "").strip()
    m = _TT_VIDEO.search(url)
    if m:
        return f"https://www.tiktok.com/@{m.group(1).lower()}/video/{m.group(2)}"
    p = urlparse(url)
    host = p.netloc.lower().removeprefix("www.") if p.netloc else ""
    return f"{p.scheme.lower() or 'https'}://{host}{p.path.rstrip('/')}" if host else url


def tiktok_video_id(url: str) -> str | None:
    m = _TT_VIDEO.search(url or "")
    return m.group(2) if m else None


def setup_logging(log_dir: Path) -> logging.Logger:
    log = logging.getLogger("pyro_factory")
    if log.handlers:
        return log
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(sh)
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(log_dir / "pyro_factory.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)
    except OSError:
        pass
    return log


class SingleInstanceLock:
    """Lock file holding the PID. A stale lock (dead PID or older than 12h) is taken over."""

    def __init__(self, path: Path) -> None:
        self.path, self.held = Path(path), False

    @staticmethod
    def _alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return True

    def acquire(self) -> bool:
        if self.path.exists():
            try:
                pid = int(self.path.read_text().strip() or 0)
            except (ValueError, OSError):
                pid = 0
            fresh = time.time() - self.path.stat().st_mtime < 12 * 3600
            if pid and pid != os.getpid() and fresh and self._alive(pid):
                return False
        self.path.write_text(str(os.getpid()))
        self.held = True
        return True

    def release(self) -> None:
        if self.held:
            try:
                self.path.unlink()
            except OSError:
                pass
            self.held = False
