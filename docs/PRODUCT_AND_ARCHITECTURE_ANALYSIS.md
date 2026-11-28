# Product and architecture analysis

Written from the code (not from the README alone) before the UI redesign. Facts about runtime behaviour come from the screenshots and the test run of 2026-11-22.

## What the product is

**Pyro Factory** is a single-user desktop tool for one owner who makes *German pyro / Feuerwerk memes* for short-form video (TikTok-style, 9:16). It does three jobs in one pipeline:

1. **Discover and judge** — find German pyro memes on TikTok, analyse them (OCR + AI), score them, and let the owner label them. Every label teaches the ranking.
2. **Research the original** — for a meme worth copying, find the original template video (usually a YouTube green-screen clip) and add it to a personal library.
3. **Compose and render** — put new German text on the template, key out the green screen (or remove the background), add a background, clips and music, and render an mp4.

The memes must always be **German**; the interface is English. There is one user, no accounts, no network service of its own.

## Users and primary workflow

One person (the owner), on Windows (the code is also developed under WSL). The workflow is a pipeline, and the navigation now says so:

```
Review  →  Research  →  Compose            (Library = the things you keep, used by Research and Compose)
label       find the     German text, greenscreen,
videos      template     background, clips, music → mp4
```

## Feature inventory (what exists in the code)

| Area | Implemented | Where |
|---|---|---|
| Discovery | monitored creators, keywords, hashtags, learned terms; yt-dlp connector (TikTok creator pages), optional TikTokApi connector; rate limits, cooldowns, a lock so CLI and UI never search at once | `pyro_factory/discovery/` |
| Analysis | temp download, frame sampling, temporal OCR (rapidocr), AI triage (Haiku 5.5 via OpenRouter, fallback JEV router), AI analysis, explainable score with caps, video deleted afterwards | `analyzer.py`, `video/`, `ai/`, `scoring/` |
| Learning | every label feeds keyword/hashtag/creator precision, calibration, and a naive-Bayes `taste` score component; corrections count 3× | `review/learning.py`, `scoring/taste.py` |
| Review UI | ranked list, streamed video (yt-dlp direct URL + local range proxy), overlay text over time, score reasons, one key per label, background discovery job | `ui/window.py`, `ui/player.py`, `ui/discover.py` |
| Research UI | YouTube search with AI-written queries and AI thumbnail look-alike ranking, duplicate detection, preparation step (trim, background removal), own memes | `ui/research.py`, `library/` |
| Compose UI | live 9:16 preview drawn by the render code, greenscreen key / rembg cut-out, drag + wheel + snapping, text layers with timing and motion, object following, clip sequence with black fades, sound mixing, undo/redo (100 steps), render in the background | `ui/composition.py`, `ui/composition_widgets.py`, `render/` |
| Library UI | templates, backgrounds, music, duplicate-safe uploads | `ui/library_view.py`, `ui/gallery.py` |
| CLI | `discover`, `analyze`, `ui`, `review`, `inspect`, `results`, `export`, `import-labels`, `label`, `suggest`, `calibrate`, stats/maintenance commands | `cli.py` |

Nothing is "planned only": the README's feature list matches the code. Unverified in the real world (per the project notes): moving objects/text on real footage (only synthetic tests), real video playback on Windows (everything was run offscreen), TikTok hashtag/keyword search (blocked for yt-dlp; the `tiktokapi` connector is untested).

## Architecture

```
main.py → pyro_factory/cli.py
pyro_factory/
  config.py  db.py  util.py  analyzer.py
  discovery/ video/ ai/ scoring/ review/ data/        (backend: no Qt)
  library/   render/                                   (media logic, no Qt)
  ui/                                                  (PySide6, the only place that imports Qt)
runtime/pyro_factory.db  (SQLite, schema v10)   results/latest.json   library/ (kept media)
```

* **Stack:** Python 3.13/3.14, SQLite (additive migrations, backed up before each one), PySide6 6.12 (Essentials + Addons + WebEngine), OpenCV, rapidocr-onnxruntime, yt-dlp, ffmpeg via imageio-ffmpeg, rembg (optional).
* **Separation:** the backend packages never import Qt. `ui/` calls them and holds only view state. `ui/data.py` is pure (filtering, sorting, formatting) and unit-tested.
* **Threads:** long work runs on `QThreadPool` / `QRunnable` jobs with signals back to the UI thread: `DiscoverJob`, render job, mask (background removal) job, tracking job, text-motion job, `CommitJob` (add to library), `Background` (research search/AI), `VideoCache` (look-ups and downloads), `StreamProxy` (local HTTP range proxy for the video widget). The UI thread only draws and handles input.
* **Data:** schema v10, 28 tables. The UI-relevant ones: `memes`, `label_history`, `video_analysis`, `ocr_observations` (discovery side); `projects`, `sources`, `assets`, `search_queries`, `search_candidates`, `source_decisions`, `duplicate_checks`, `overlay_layers`, `text_tracks`, `clips`, `renders` (studio side). Rejected or labelled videos are never deleted.
* **Where media lives:** analysed Pyro videos are temporary; templates, backgrounds, music, thumbnails and renders are kept under `library/`.

## UI structure before the redesign

* One `QMainWindow` with a **top segmented control** (Review / Research / Composition / Library) over a `QStackedWidget`; one dark stylesheet in `ui/theme.py`.
* Pages: `ReviewWindow` itself (review page), `ResearchPage`, `CompositionPage` (2 300 lines), `LibraryPage`.
* Shared widgets in `ui/widgets.py` (list model + delegate, chips, flow layout, score breakdown, text timeline); dialogs: duplicate, new meme, add clip, prepare (trim + background removal).
* No shared button/card/empty-state components: each page set its own `objectName`s and inline `setStyleSheet` strings.

## Technical constraints that shaped the redesign

1. **Public attribute names are used by about 260 tests** (`win.seg`, `win.nav`, `win.status`, `win.find_btn`, `composition.canvas`, …). The redesign keeps them.
2. **Existing data must survive.** No schema or file-layout change was made; nothing in `library/`, `runtime/` or `results/` is touched by the UI work.
3. **The preview and the render share one `Compositor`.** Layout changes must not change what is drawn.
4. **Qt Multimedia / WebEngine need system libraries** that WSL lacks; QA ran offscreen with the libraries extracted to a temp folder (see `QA_AND_TEST_RESULTS.md`). Real playback was not exercised.
5. **Fonts differ by platform.** The stylesheet asks for Segoe UI Variable / Segoe UI / Inter / Noto Sans; screenshots made under WSL fall back to DejaVu Sans, which is wider than Segoe UI, so they are a conservative check of text fitting.
6. **Laptop screens are narrow.** A 1920×1080 laptop at 125–150 % scaling gives 1280–1536 logical pixels; the layouts are checked at 1280×720.
