"""Look for new memes from the window: one discovery cycle (monitored creators, keywords, hashtags), then the analysis of what it found
(AI triage, OCR, AI analysis), exactly what `python main.py discover` does, in a background thread with progress and a stop button.
It takes the same lock file as the command line, so the two never run at once.
"""

from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, QRunnable, Signal

from pyro_factory import db
from pyro_factory.analyzer import Analyzer
from pyro_factory.config import resolve
from pyro_factory.db import get_state, set_state
from pyro_factory.discovery.connector import make_connector
from pyro_factory.discovery.engine import Engine
from pyro_factory.discovery.suggest import suggest_terms
from pyro_factory.review.results import write_results
from pyro_factory.util import SingleInstanceLock, iso, iso_in

log = logging.getLogger("pyro_factory")


class _Signals(QObject):
    progress = Signal(str)
    done = Signal(dict)


class DiscoverJob(QRunnable):
    def __init__(self, cfg: dict) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.cfg, self.stop, self.sig = cfg, threading.Event(), _Signals()

    def run(self) -> None:
        path = resolve(self.cfg, "database")
        lock = SingleInstanceLock(path.parent / "pyro_factory.lock")
        if not lock.acquire():
            return self.sig.done.emit({"error": "Another discovery or analysis is already running (python main.py discover?)."})
        conn = None
        try:
            conn = db.connect(path)
            started = iso()
            self.sig.progress.emit("Searching for new videos…")
            engine = Engine(conn, self.cfg, make_connector(self.cfg), should_stop=self.stop.is_set,
                            on_unit=lambda i, n, unit: self.sig.progress.emit(f"Searching {i + 1}/{n}: {unit[0]} {unit[2]}"))
            stats = engine.run_cycle()
            results = []
            if self.cfg["analysis"]["enabled"] and not self.stop.is_set():
                results = Analyzer(conn, self.cfg, should_stop=self.stop.is_set).analyze_pending(
                    self.cfg["analysis"]["max_per_run"],
                    on_progress=lambda i, n, vid: self.sig.progress.emit(f"Analysing {i + 1}/{n} (watching the video, reading its text)…"))
            added = suggest_terms(conn, self.cfg) if not self.stop.is_set() else []
            cost = conn.execute("SELECT COALESCE(SUM(ai_cost_usd),0) FROM video_analysis WHERE finished_at>=?", (started,)).fetchone()[0]
            set_state(conn, "last_discover_at", iso())
            write_results(conn, self.cfg, None, started)
            self.sig.done.emit({"new": stats.new_videos, "creators": stats.new_creators, "note": stats.note, "stopped": self.stop.is_set(),
                                "analysed": sum(r.status == "ok" for r in results), "rejected": sum(r.status == "rejected" for r in results),
                                "failed": sum(r.status == "failed" for r in results), "terms": added, "cost": round(cost, 4)})
        except Exception as e:                                   # a worker thread must never die silently
            log.exception("discovery from the window failed")
            self.sig.done.emit({"error": f"{type(e).__name__}: {e}"})
        finally:
            if conn is not None:
                conn.close()
            lock.release()


def due(conn, cfg: dict) -> bool:
    """True when the last discovery is older than limits.cycle_interval_minutes (so the automatic one does not hammer TikTok)."""
    return get_state(conn, "last_discover_at", "") < iso_in(-cfg["limits"]["cycle_interval_minutes"] / 60)
