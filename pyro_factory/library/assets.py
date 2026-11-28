"""The personal media library: template videos, background images/videos and thumbnails.

* Files are content-addressed (`<library>/<folder>/<hash[:2]>/<sha256><ext>`), so the same bytes are never stored twice.
* A file is first copied to `<library>/.incoming/` and moved into place atomically; only then is the database row written.
  `recover()` removes what an interrupted import left behind.
* Paths in the database are relative to the library folder, so the folder can be moved.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import uuid
from pathlib import Path

import cv2

from pyro_factory.config import resolve
from pyro_factory.library import media
from pyro_factory.util import iso

log = logging.getLogger("pyro_factory")

KINDS = ("template_video", "background_image", "background_video", "thumbnail", "audio", "cutout_mask")
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wma"}
FOLDER = {"template_video": "templates", "background_image": "backgrounds", "background_video": "backgrounds", "thumbnail": "thumbs",
          "audio": "audio", "cutout_mask": "cutouts"}
THUMB_SIDE = 320


class AssetError(Exception):
    pass


def root(cfg: dict) -> Path:
    p = resolve(cfg, "library")
    (p / ".incoming").mkdir(parents=True, exist_ok=True)
    return p


def abs_path(cfg: dict, asset) -> Path:
    return root(cfg) / asset["path"]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kind_for(path: Path, want: str = "background") -> str:
    """background -> background_image / background_video by extension; template -> template_video."""
    ext = path.suffix.lower()
    if want == "audio":
        if ext not in AUDIO_EXT:
            raise AssetError(f"{path.name}: not an audio file ({', '.join(sorted(AUDIO_EXT))})")
        return "audio"
    if want == "template":
        if ext not in VIDEO_EXT:
            raise AssetError(f"{path.name}: a template must be a video ({', '.join(sorted(VIDEO_EXT))})")
        return "template_video"
    if ext in IMAGE_EXT:
        return "background_image"
    if ext in VIDEO_EXT:
        return "background_video"
    raise AssetError(f"{path.name}: unsupported file type {ext or '(none)'}")


def probe(path: Path, kind: str) -> dict:
    """width, height, duration_sec (videos) read with OpenCV. Raises AssetError for files that are not readable media."""
    if kind in ("background_image", "thumbnail"):
        img = cv2.imread(str(path))
        if img is None:
            raise AssetError(f"{path.name}: not a readable image")
        return {"width": img.shape[1], "height": img.shape[0], "duration_sec": None}
    if kind == "audio":
        length = media.duration(path)
        if not length:
            raise AssetError(f"{path.name}: not a readable audio file")
        return {"width": None, "height": None, "duration_sec": length}
    cap = cv2.VideoCapture(str(path))
    try:
        ok, _ = cap.read()
        if not ok:
            raise AssetError(f"{path.name}: not a readable video")
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        return {"width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)),
                "duration_sec": round(n / fps, 2) if fps > 0 and n > 0 else None}
    finally:
        cap.release()


def grab_frame(path: Path, kind: str, at: float = 0.3):
    """One BGR frame (images: the image; videos: at `at` of the duration)."""
    if kind in ("background_image", "thumbnail"):
        return cv2.imread(str(path))
    cap = cv2.VideoCapture(str(path))
    try:
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        if n > 1:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(n * at))
        ok, frame = cap.read()
        return frame if ok else None
    finally:
        cap.release()


def frames_at(path: Path, count: int) -> list[tuple[float, "object"]]:
    """`count` evenly spaced (seconds, BGR frame) pairs from a video."""
    cap = cv2.VideoCapture(str(path))
    out = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if n <= 0:
            return out
        for k in range(count):
            idx = min(n - 1, int((k + 0.5) * n / count))
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, fr = cap.read()
            if ok:
                out.append((round(idx / fps, 2), fr))
    finally:
        cap.release()
    return out


def _place(cfg: dict, src: Path, kind: str, digest: str) -> str:
    """Copy `src` into the library atomically; returns the relative path. An existing identical file is reused."""
    rel = Path(FOLDER[kind]) / digest[:2] / f"{digest}{src.suffix.lower()}"
    dest = root(cfg) / rel
    if dest.exists():
        return rel.as_posix()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = root(cfg) / ".incoming" / f"{uuid.uuid4().hex}.part"
    try:
        shutil.copyfile(src, tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return rel.as_posix()


def _thumbnail(conn, cfg: dict, src: Path, kind: str, parent_id: int):
    frame = grab_frame(src, kind)
    if frame is None:
        return None
    big = max(frame.shape[:2])
    if big > THUMB_SIDE:
        frame = cv2.resize(frame, None, fx=THUMB_SIDE / big, fy=THUMB_SIDE / big, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if not ok:
        return None
    tmp = root(cfg) / ".incoming" / f"{uuid.uuid4().hex}.jpg"
    tmp.write_bytes(buf.tobytes())
    try:
        row, _ = import_file(conn, cfg, tmp, "thumbnail", filename=f"thumb_{parent_id}.jpg", parent_id=parent_id, with_thumb=False)
    finally:
        tmp.unlink(missing_ok=True)
    return row


def import_file(conn, cfg: dict, path: Path | str, kind: str, filename: str | None = None, parent_id: int | None = None,
                with_thumb: bool = True) -> tuple:
    """Add a file to the library. Returns (asset row, created). Identical content of the same kind is never stored twice:
    the existing row comes back with created=False."""
    path = Path(path)
    if kind not in KINDS:
        raise AssetError(f"unknown asset kind {kind!r}")
    if not path.is_file():
        raise AssetError(f"{path}: file not found")
    digest = sha256_file(path)
    row = conn.execute("SELECT * FROM assets WHERE content_hash=? AND kind=?", (digest, kind)).fetchone()
    if row:
        return row, False
    meta = probe(path, kind)
    rel = _place(cfg, path, kind, digest)
    try:
        with conn:
            cur = conn.execute("INSERT INTO assets(kind,path,filename,size_bytes,duration_sec,width,height,content_hash,parent_asset_id,created_at)"
                               " VALUES(?,?,?,?,?,?,?,?,?,?)", (kind, rel, filename or path.name, path.stat().st_size, meta["duration_sec"],
                                                                meta["width"], meta["height"], digest, parent_id, iso()))
    except Exception:
        # keep the file only if some other row already points at it
        if not conn.execute("SELECT 1 FROM assets WHERE path=?", (rel,)).fetchone():
            (root(cfg) / rel).unlink(missing_ok=True)
        raise
    asset_id = cur.lastrowid
    if with_thumb and kind not in ("thumbnail", "audio", "cutout_mask"):
        thumb = _thumbnail(conn, cfg, root(cfg) / rel, kind, asset_id)
        if thumb:
            with conn:
                conn.execute("UPDATE assets SET thumb_asset_id=? WHERE asset_id=?", (thumb["asset_id"], asset_id))
    return conn.execute("SELECT * FROM assets WHERE asset_id=?", (asset_id,)).fetchone(), True


def get(conn, asset_id: int | None):
    return conn.execute("SELECT * FROM assets WHERE asset_id=?", (asset_id,)).fetchone() if asset_id else None


def thumb_path(conn, cfg: dict, asset) -> Path | None:
    """Path of the thumbnail file of an asset (images are their own thumbnail source)."""
    t = get(conn, asset["thumb_asset_id"]) if asset["thumb_asset_id"] else None
    p = abs_path(cfg, t) if t else (abs_path(cfg, asset) if asset["kind"] == "background_image" else None)
    return p if p and p.exists() else None


def list_assets(conn, kinds: tuple[str, ...], query: str = "") -> list:
    marks = ",".join("?" * len(kinds))
    rows = conn.execute(f"SELECT * FROM assets WHERE kind IN ({marks}) ORDER BY created_at DESC, asset_id DESC", kinds).fetchall()
    words = query.lower().split()
    return [r for r in rows if all(w in (r["filename"] or "").lower() for w in words)]


def usage(conn, asset_id: int) -> int:
    """How many projects use this asset as background or (via its source) as template."""
    n = conn.execute("SELECT COUNT(*) FROM projects WHERE background_asset_id=?", (asset_id,)).fetchone()[0]
    n += conn.execute("SELECT COUNT(*) FROM projects p JOIN sources s ON s.source_id=p.source_id WHERE s.file_asset_id=?", (asset_id,)).fetchone()[0]
    return n


def recover(conn, cfg: dict) -> int:
    """After a crash: delete half-copied files in .incoming and mark sources that were mid-download as interrupted."""
    n = 0
    inc = root(cfg) / ".incoming"
    for p in inc.iterdir():
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)
        n += 1
    with conn:
        cur = conn.execute("UPDATE sources SET download_status='interrupted', updated_at=? WHERE download_status='downloading'", (iso(),))
    return n + cur.rowcount
