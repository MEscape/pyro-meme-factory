"""Watch a TikTok without downloading it first.

TikTok's own player cannot be embedded (see ui/player.py), but its video files are plain HTTP and support byte ranges. `resolve()` asks
yt-dlp for the direct file address (one request, about a second, no download); `StreamProxy` is a tiny server on 127.0.0.1 that
forwards the player's range requests to TikTok with the headers and cookies TikTok wants (Qt's media player cannot send them itself).
Playback starts with the first bytes; nothing is written to disk.
"""

from __future__ import annotations

import logging
import secrets
import threading
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pyro_factory.video.fetch import AcquireError, check_has_video, tool_options

log = logging.getLogger("pyro_factory")
PASS_THROUGH = ("Content-Type", "Content-Length", "Content-Range")


@dataclass
class Stream:
    url: str
    headers: dict
    duration: float | None = None


def resolve(url: str, fmt: str, timeout: int = 30) -> Stream:
    """Direct, streamable address of one public video. Raises AcquireError when that is not possible (photo post, private video,
    a format that needs merging...); the caller then falls back to a normal download."""
    try:
        import yt_dlp
    except ImportError as e:
        raise AcquireError("yt-dlp is not installed (pip install yt-dlp)") from e
    opts = {"format": fmt, "quiet": True, "no_warnings": True, "noplaylist": True, "socket_timeout": timeout, "cachedir": False,
            **tool_options()}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
            if not info:
                raise AcquireError("no video info")
            check_has_video(info)
            if info.get("requested_formats") or not info.get("url") or info.get("protocol", "https") not in ("https", "http"):
                raise AcquireError("this video cannot be streamed as one file")
            headers = dict(info.get("http_headers") or {})
            cookie = ydl.cookiejar.get_cookie_header(info["url"])
            if cookie:
                headers["Cookie"] = cookie
            return Stream(info["url"], headers, info.get("duration"))
    except AcquireError:
        raise
    except Exception as e:                                      # yt_dlp.DownloadError etc.
        raise AcquireError(str(e).splitlines()[-1][:300]) from e


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:                      # keep the console quiet
        pass

    def do_HEAD(self) -> None:
        self._serve(head=True)

    def do_GET(self) -> None:
        self._serve(head=False)

    def _serve(self, head: bool) -> None:
        import requests
        stream = self.server.routes.get(self.path.strip("/"))
        if stream is None:
            return self.send_error(404)
        headers = dict(stream.headers)
        if self.headers.get("Range"):
            headers["Range"] = self.headers["Range"]
        try:
            up = requests.get(stream.url, headers=headers, stream=True, timeout=(10, 30))
        except requests.RequestException as e:
            log.info("stream upstream failed: %s", type(e).__name__)
            return self.send_error(502)
        try:
            self.send_response(up.status_code)
            for k in PASS_THROUGH:
                if k in up.headers:
                    self.send_header(k, up.headers[k])
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            if not head:
                for chunk in up.iter_content(65536):
                    self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionError, TimeoutError):  # the player closed the connection (seek, next video)
            pass
        finally:
            up.close()


class StreamProxy:
    """Local range-forwarding server. `add()` returns the local address to give to the media player."""

    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.server.daemon_threads = True
        self.server.routes = {}
        self.thread = threading.Thread(target=self.server.serve_forever, name="stream-proxy", daemon=True)
        self.thread.start()

    def add(self, stream: Stream) -> str:
        token = secrets.token_urlsafe(12)
        self.server.routes[token] = stream
        return f"http://127.0.0.1:{self.server.server_address[1]}/{token}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
