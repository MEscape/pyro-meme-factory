"""What the owner's labels teach the ranking: a small naive-Bayes "taste" model.

Features of a video: the words of its caption and overlay text, its non-generic hashtags, its creator and its meme format.
Every label (meme = positive; not_meme / footage = negative; unsure is ignored) adds its features to the counts. A label that
CORRECTS the algorithm (the algorithm said meme and the owner said no, or the reverse) counts `learning.correction_weight` times as
much as a label that only confirms it: confirmations teach little, mistakes teach a lot.

The result is one more score component (`taste`, 0..1). It stays unknown, and therefore out of the score, until there are
`learning.calibrate_min_each` labels of both kinds. A labelled video is scored WITHOUT its own label (leave-one-out), so a label
never moves the score of its own video.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter

from pyro_factory.discovery.keywords import HASHTAG_STOP, STOPWORDS
from pyro_factory.scoring.scoring import MEME_CLASSES
from pyro_factory.util import norm_tag

POSITIVE = "meme"
NEGATIVE = ("not_meme", "footage")


def features(caption: str, tags: list[str], overlay: str, creator: str, meme_format: str) -> set[str]:
    words = re.findall(r"[a-zäöüß]{4,}", re.sub(r"https?://\S+|[@#]\S+", " ", f"{caption} {overlay}".lower()))
    out = {f"w:{w}" for w in words if w not in STOPWORDS}
    out |= {f"#{t}" for t in (norm_tag(x) for x in tags) if t and t not in HASHTAG_STOP}
    if creator:
        out.add(f"@{creator.lower()}")
    if meme_format:
        out.add(f"fmt:{meme_format}")
    return out


def row_features(row) -> set[str]:
    return features(row["caption"] or "", json.loads(row["hashtags_json"] or "[]"), row["overlay_text"] or "", row["creator"] or "",
                    row["meme_format"] or "")


class Taste:
    def __init__(self) -> None:
        self.pos: Counter = Counter()
        self.neg: Counter = Counter()
        self.n_pos = self.n_neg = 0.0
        self.count_pos = self.count_neg = 0

    def add(self, feats: set[str], positive: bool, weight: float) -> None:
        (self.pos if positive else self.neg).update({f: weight for f in feats})
        if positive:
            self.n_pos += weight
            self.count_pos += 1
        else:
            self.n_neg += weight
            self.count_neg += 1

    def ready(self, min_each: int) -> bool:
        return self.count_pos >= min_each and self.count_neg >= min_each

    def score(self, feats: set[str], own: tuple[bool, float] | None = None) -> tuple[float, list[str]] | None:
        """(0..1, evidence) or None when no feature of the video was ever seen in a label. `own` = (positive, weight) of this
        video's own label, removed from the counts first (leave-one-out)."""
        n_pos, n_neg = self.n_pos - (own[1] if own and own[0] else 0), self.n_neg - (own[1] if own and not own[0] else 0)
        a = 1.0
        seen: list[tuple[float, str]] = []
        for f in feats:
            p = self.pos[f] - (own[1] if own and own[0] else 0)
            n = self.neg[f] - (own[1] if own and not own[0] else 0)
            if p + n <= 0:
                continue
            seen.append((math.log((p + a) / (n_pos + 2 * a)) - math.log((n + a) / (n_neg + 2 * a)), f))
        if not seen:
            return None
        mean = sum(r for r, _ in seen) / len(seen)
        shrink = len(seen) / (len(seen) + 2)                      # a single matching word is weak evidence
        value = 1 / (1 + math.exp(-2 * mean * shrink))
        top = sorted(seen, key=lambda x: -abs(x[0]))[:3]
        return value, [f"{f} → {'memes' if r > 0 else 'not memes'}" for r, f in top]


def fit(conn, cfg: dict) -> Taste:
    """Train on every labelled video. The algorithm's own verdict is the one stored with the owner's first label."""
    weight = cfg["learning"]["correction_weight"]
    potential = cfg["scoring"]["potential"]
    model = Taste()
    for r in conn.execute(
            "SELECT m.caption, m.hashtags_json, m.overlay_text, m.creator, m.meme_format, m.user_label, "
            "(SELECT score_at_label FROM label_history h WHERE h.video_id=m.id ORDER BY h.label_id LIMIT 1) AS first_score, "
            "(SELECT class_at_label FROM label_history h WHERE h.video_id=m.id ORDER BY h.label_id LIMIT 1) AS first_class "
            "FROM memes m WHERE m.corpus='pyro_de' AND m.user_label IN ('meme','not_meme','footage')"):
        positive = r["user_label"] == POSITIVE
        said_meme = (r["first_class"] or "") in MEME_CLASSES and (r["first_score"] or 0) >= potential
        model.add(row_features(r), positive, weight if positive != said_meme else 1.0)
    return model


def load(conn, cfg: dict) -> Taste | None:
    """The trained model, or None while there are too few labels."""
    model = fit(conn, cfg)
    return model if model.ready(cfg["learning"]["calibrate_min_each"]) else None


def value(model: Taste | None, conn, cfg: dict, video_id: str, label: str, feats: set[str]) -> tuple[float, list[str]] | None:
    """The `taste` component of one video, or None while the model is not ready or knows nothing about the video."""
    return model.score(feats, own_weight(conn, cfg, video_id, label)) if model else None


def own_weight(conn, cfg: dict, video_id: str, label: str) -> tuple[bool, float] | None:
    """(positive, weight) this video's label contributed in fit(); None for unlabelled / unsure."""
    if label != POSITIVE and label not in NEGATIVE:
        return None
    r = conn.execute("SELECT score_at_label, class_at_label FROM label_history WHERE video_id=? ORDER BY label_id LIMIT 1", (video_id,)).fetchone()
    said_meme = bool(r) and (r["class_at_label"] or "") in MEME_CLASSES and (r["score_at_label"] or 0) >= cfg["scoring"]["potential"]
    return label == POSITIVE, cfg["learning"]["correction_weight"] if (label == POSITIVE) != said_meme else 1.0
