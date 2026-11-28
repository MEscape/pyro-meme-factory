"""Embedded YouTube preview (YouTube's own iframe player inside an off-the-record Qt web view).

YouTube rejects embeds that arrive without a referrer (error 153), so the iframe lives in a small page with a base URL.
Qt's web engine plays YouTube's VP9/AV1 streams. If it is missing the preview says so and offers the link instead.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QLabel, QPushButton, QStackedLayout, QWidget

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEB_ERROR = ""
except ImportError as _e:
    WEB_ERROR = str(_e)

PAGE = ('<!doctype html><meta charset="utf-8"><meta name="referrer" content="strict-origin-when-cross-origin">'
        '<style>html,body{{margin:0;height:100%;background:#08090c}}iframe{{border:0;width:100%;height:100%}}</style>'
        '<iframe src="https://www.youtube.com/embed/{vid}?autoplay={play}&rel=0&playsinline=1&modestbranding=1" '
        'allow="autoplay; encrypted-media; fullscreen" referrerpolicy="strict-origin-when-cross-origin" allowfullscreen></iframe>')


class YoutubePreview(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.video_id = ""
        self.stack = QStackedLayout(self)
        self.msg = QLabel("Choose “Preview” on a result to watch it here.")
        self.msg.setAlignment(Qt.AlignCenter)
        self.msg.setWordWrap(True)
        self.msg.setObjectName("muted")
        self.msg.setStyleSheet("background: #08090c; border-radius: 10px; padding: 10px;")
        self.stack.addWidget(self.msg)
        self.view = None
        if not WEB_ERROR:
            self.profile = QWebEngineProfile()                            # off the record: no cookies or cache survive
            self.page = QWebEnginePage(self.profile)                      # (kept as plain attributes: Qt then releases them in a safe order)
            self.page.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
            self.view = QWebEngineView()
            self.view.setPage(self.page)
            self.view.setFocusPolicy(Qt.NoFocus)
            self.stack.addWidget(self.view)
        self.setMinimumHeight(200)

    def show_video(self, video_id: str, play: bool = True) -> None:
        self.video_id = video_id
        if self.view is None:
            self.msg.setText(f"The embedded preview is unavailable ({WEB_ERROR.splitlines()[0][:120]}).\nInstall PySide6-WebEngine, or use “Open on YouTube”.")
            return
        self.page.setHtml(PAGE.format(vid=video_id, play=int(play)), QUrl("https://pyro-factory.local/"))
        self.stack.setCurrentIndex(1)

    def clear(self) -> None:
        self.video_id = ""
        if self.view is not None:
            self.page.setUrl(QUrl("about:blank"))
        self.stack.setCurrentIndex(0)

    def shutdown(self) -> None:
        self.clear()


def open_on_youtube_button(get_url) -> QPushButton:
    b = QPushButton("Open on YouTube ↗")
    b.setObjectName("link")
    b.clicked.connect(lambda: get_url() and QDesktopServices.openUrl(QUrl(get_url())))
    return b
