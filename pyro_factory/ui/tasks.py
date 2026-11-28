"""Small Qt helpers: run work off the UI thread (with its own database connection) and load thumbnails."""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QUrl, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from pyro_factory import db
from pyro_factory.config import resolve

log = logging.getLogger("pyro_factory")


class _Done(QObject):
    done = Signal(object, object)          # result, error text ("" when fine)


class _Job(QRunnable):
    def __init__(self, fn: Callable, cfg: dict, sig: _Done) -> None:
        super().__init__()
        self.fn, self.cfg, self.sig = fn, cfg, sig

    def run(self) -> None:
        conn = None
        try:
            conn = db.connect(resolve(self.cfg, "database"))       # sqlite connections must not cross threads
            for attempt in range(4):                               # the window and another background job may write at the same moment
                try:
                    result = self.fn(conn)
                    break
                except sqlite3.OperationalError as e:
                    if "locked" not in str(e) or attempt == 3:
                        raise
                    conn.rollback()
                    time.sleep(0.5 * (attempt + 1))
            self.sig.done.emit(result, "")
        except Exception as e:
            log.warning("Background task failed: %s: %s", type(e).__name__, e)
            self.sig.done.emit(None, f"{type(e).__name__}: {e}")
        finally:
            if conn is not None:
                conn.close()


class Background:
    """`Background(cfg).run(fn, on_done)`: fn(conn) runs in a pool thread; on_done(result, error) runs on the UI thread."""

    def __init__(self, cfg: dict) -> None:
        self.cfg = cfg
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(2)
        self._live: set = set()
        self.closed = False

    def run(self, fn: Callable, on_done: Callable[[object, str], None]) -> None:
        sig = _Done()
        self._live.add(sig)

        def finish(result, error, sig=sig):
            self._live.discard(sig)
            if not self.closed:                 # the window is gone: its connection and widgets must not be touched
                on_done(result, error)
        sig.done.connect(finish)
        self.pool.start(_Job(fn, self.cfg, sig))

    def close(self) -> None:
        self.closed = True
        self.pool.waitForDone(5000)


class Thumbs(QObject):
    """Loads images from URLs once, keeps them in memory (nothing is written to disk)."""
    ready = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.net = QNetworkAccessManager(self)
        self.cache: dict[str, QPixmap] = {}
        self._asked: set[str] = set()

    def get(self, url: str) -> QPixmap | None:
        if not url:
            return None
        if url in self.cache:
            return self.cache[url]
        if url not in self._asked:
            self._asked.add(url)
            reply = self.net.get(QNetworkRequest(QUrl(url)))
            reply.finished.connect(lambda r=reply, u=url: self._done(r, u))
        return None

    def _done(self, reply, url: str) -> None:
        pix = QPixmap()
        if reply.error() == reply.NetworkError.NoError and pix.loadFromData(bytes(reply.readAll())):
            self.cache[url] = pix
            self.ready.emit(url)
        reply.deleteLater()
