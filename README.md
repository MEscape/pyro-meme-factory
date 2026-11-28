# Pyro Factory — German Pyro meme discovery and analysis (TikTok)

Finds German Feuerwerk / Pyro-Szene / Silvester memes, **watches** them (temporary download, temporal OCR, AI), explains every score
and writes everything into **one JSON file you can review**. Python + SQLite. No editing/rendering. **Memes must be German:** non-German
on-screen text is capped out of the ranking.

## Setup
    python -m venv .venv && .venv/bin/pip install -r requirements.txt
    cp .env.example .env        # put your OpenRouter key in OPENROUTER_API_KEY (Haiku 5.5 does triage, analysis, research and suggestions; the JEV router is the fallback; see `ai.model` in config.py)

## Daily use
    python main.py discover --creator pyros_fourlife   # find videos, analyse the queue, write results/latest.json
    python main.py ui                                  # review window: video, texts, score reasons, one key per label
    python main.py calibrate --apply                   # (after >= 5 meme and >= 5 not_meme labels) learn weights/threshold from them

### The window (`python main.py ui`) — four pages
A navigation rail on the left follows the workflow: **Review → Research → Compose**, then the **Library**. Each page has a title and a one-line purpose;
`Ctrl+1…4` switch pages; the rail shows only icons below 1500 px width (toggle at its bottom, remembered). Empty screens always say why and what to do next;
results of background work (search finished / failed) appear as a short message at the bottom. The design rules and components are in `docs/DESIGN_SYSTEM.md`.

* **Review** — **Find new memes** (toolbar) runs one discovery cycle (monitored creators, keywords, hashtags) and then analyses what it found, in the
  background with progress in the status bar and a Stop button (same as `python main.py discover`; it takes the same lock, so both never run at once).
  When everything worth reviewing is labelled it starts by itself (also at start-up), at most once per `limits.cycle_interval_minutes`; switch off with
  `"ui": {"auto_discover": false}`. The tabs **Likely** (meme + maybe, the default) · Meme · Maybe · Not meme · AI-rejected · Other · All hide what the
  AI rejected or scored very low until you open their tab (they stay in the database: you can overrule the AI, and they are not found and analysed
  again); the numbers on the tabs follow the status, search and score filters. Ranked list with filters, the TikTok video **streamed** (no download: yt-dlp looks up the file address in about a second and a local
  range proxy feeds the player; the next two videos are looked up in advance; if streaming fails it falls back to a temporary download), overlay
  text over time (click to jump), AI-read text, joke, chips, score bars with evidence. **M** meme, **N** not meme, **F** footage, **U** unsure; the
  next unlabelled video opens at once. **Every label teaches the system** (below) and the status line says what changed. Labels go into the
  database (history kept) and `results/latest.json` is refreshed when you close the window. TikTok photo slideshows (no video) say so.
* **Research** — *+ New meme* makes a meme **of your own** (no Pyro meme to copy): start from a template that is already in the library, or search for
  one right here (the same YouTube search, then Add to library with the preparation step). Own memes are listed first, tagged OWN. **Discard** takes any meme
  out of the lists by hand (status filter *Active* is the default; *Discarded* / *Done* show them, *Bring back* restores); nothing is deleted, and a discovered
  video stays in the database, so it is not found or analysed again. For every meme worth researching (left): the Pyro video and its original template side by side, overlay text, the AI's template guess
  (labelled as an estimate), and on the right the **search for the original on YouTube**. The AI (Haiku 5.5, ≈ 0.05 ct) **looks at frames of the meme**
  and writes queries; the best three are searched together, and the AI then **compares every result's thumbnail with the meme's frames** and sorts
  the cards by that *look-alike* estimate (it ignores the fireworks backdrop and text; it never identifies people, so it often cannot *name* a
  template but can still find it). Every query ends in "meme" (the **+ meme** box switches that off), suggested queries are one-click chips, the
  query box is editable and keeps a history. Cards show thumbnail, title, channel, length, the AI look-alike badge with its reason, the plain text
  estimate, and *Correct / Incorrect / Uncertain* — click the active one again to take it back. A click on a card loads its YouTube preview. **Add to library** checks for duplicates first (video ID, normalised URL, same title+channel, thumbnail
  and video-frame similarity); a duplicate shows *This video already exists* with the existing entry, a possible duplicate lets you compare both.
  **Add to library** downloads into a private folder and then opens the **preparation** (nothing is in the library yet): play the video, choose the
  **start and end** of the part you need (a video is often too long or holds several memes; *set to here* buttons, loop preview) and, for a meme that
  is not on a greenscreen, **remove its background** (rembg; model choice, a one-frame preview over a checkerboard). Only then is the template cut,
  cut out and saved — the cut file, its **stored cut-out mask** and the database row. Another section of a video that is already in the library is its
  own entry (*Add another section of this video* in the duplicate dialog). *No matching source found* is an explicit, confirmed decision.
* **Compose** — opens the meme you were editing (or the latest one); a **live 9:16 short-format preview** drawn by the same code that renders the final file. The **This meme uses a greenscreen** checkbox (the
  colour analysis only suggests) keys the green out immediately (checkerboard = transparent); one click on a background (image or looping video; an upload
  is used at once) replaces it. **Meme, background and text have the same controls**, each in its own card: **Size**, **X** and **Y** (the object's centre in
  % of the frame; 50 / 50 = middle) as fields with arrows, typing, **or pressing on the number and dragging up / down** (Shift = fine), and a **Reset** that
  goes back to where it was initially (meme: the automatic framing — a 9:16 clip fills the frame, other shapes are shown whole on blurred edges, a greenscreen
  subject fills the frame and stands on the bottom edge; background: fills the frame; text: automatic position *and* size). In the preview: **drag** to move,
  **wheel** to scale, with **snapping** to the frame's centre, edges and thirds (texts: centre, thirds and a safe margin; pink guides; hold **Alt** for free
  movement). *Mouse moves:* Meme / Background / Text picks what a drag on empty picture moves; a text is grabbed **by its letters** (never by its invisible
  box), so the meme underneath stays draggable. Every text has its own size and position; texts wrap and shrink by themselves with their length.
  **Ctrl+Z / Ctrl+Y** (or Ctrl+Shift+Z, or the Undo / Redo buttons) undo and redo every change: moving, scaling, resetting, text edits, greenscreen,
  background, sound, text preset, meme length, text times, added / deleted texts, followed objects (100 steps per meme; a drag, a slider or a scrub is one
  step). **Sound:** the *Sound* card has a switch **and a volume (0-200 %)** for the meme's own sound, the
  background video's sound (video backgrounds only) and **music** (pick a song from the library or upload one; it loops and fades out at the end); the
  preview plays them (Qt plays at most 100 %, boosting is audible in the render) and the render mixes what is on. **Cut-out for memes without greenscreen:** *Remove the background of this meme* (also available later for any library template) stores a mask video with the template; it then works like the greenscreen key (background card, size, position, snapping …) and every meme that uses the template reuses it. **Render video** (1080p or 720p) writes an mp4 (H.264) into
  `library/renders/` in the background with a progress bar, the element being drawn right now and a cancel button; finished renders are listed with
  Open / Show in folder. When a render is finished a pop-up asks **"Mark this meme as done?"** — yes takes it out of the lists (it stays in the database,
  nothing is deleted); *Mark as done* and *Discard* are also buttons above the preview.

  **Meme length:** the *Meme length* card cuts only the meme (From / To in seconds of the template, with *playhead* buttons); the background loops, the music
  follows the new length and the meme's own sound is cut to match; texts keep their times. **When each text is shown:** a timeline under the text list has one
  bar per text (drag the ends or the bar, click empty space to jump; or type From / To; *the whole time*); *+ Add text* / *Delete text* work for every meme.
  **A text that follows something:** *Find objects* proposes, best guess first, what the text could follow at the playhead (the cut-out subject, its head,
  the part that moves most — guesses from the picture, labelled "probably", no object-recognition model), or *Draw a region…* yourself; *Follow it* tracks it
  with optical flow through the text's time span (forwards and backwards from the playhead) and stores the track; the text keeps its offset to the object.
  **Grabbing:** what is under the mouse is grabbed — a text by its letters, the meme where it is opaque, otherwise the background — whatever "Mouse moves"
  says (that only decides when nothing is under the cursor); a blue outline shows what a press would grab. Meme chooser, *+ New meme* at the top.

  **Clips — the finished video is a sequence.** The meme is the first clip; *+ Add video / image* appends anything from the library (a video, or an image shown for a
  number of seconds). Each join **fades out to black and back in** (*Black fade*, 0 = hard cut; optional fade in at the start / out at the end). The strip at the
  top shows every clip with its length; click to select, drag the edge to shorten, drag a clip to reorder (or *Earlier / Later*). **The total length is the sum of
  all clips**, the preview, the music and "the whole time" of a text follow it, and a text can *span the selected clip*. A selected video / image clip has its own
  Size / X / Y, from / to (video) or seconds (image) and its own sound switch + volume; scrubbing or playing into a clip selects it. **A background is only
  asked for when the meme is keyed** (greenscreen / cut-out): a meme without greenscreen plus an image is a complete video.

  **Where the text sits.** *As in the Pyro video* = the middle of the box where the analysis read the text (both x and y; the note under *Where the text sits*
  says so), *Top / Middle / Bottom* are presets that override it, and dragging a text gives it a place of its own. If the original text **moved** (slides, bounces),
  a single average position is wrong: the analysis stores the path of text it saw moving; for older analyses *Measure the original's movement* streams the Pyro video
  again (nothing is stored), reads the text on up to ~40 frames and keeps its path. *Move like the original text* then plays that path (relative to the place the text
  has); switch it off to get the static position back. A text that did not move simply has no path.
* **Library** — all templates (status, section, cut-out, file, how many memes use them), all backgrounds, all **music**, and all **Rendered Videos** (with category filter, favorites, upload status and one-click *Publish Short →*).
* **Publish** (`Ctrl+5`) — **YouTube Shorts Publishing Center** (2 Tabs: *Hochladen* | *Verlauf & Statistik*): fertigen Short wählen, 1-Klick Titel (*Overlay + #Hashtags*, *Nur Overlay*, *🎲 Zufall* oder deutsche Titel-Vorlagen), 6 deutsche Hashtag-Gruppen, Beschreibung & Sichtbarkeit — und direkt per **YouTube Data API v3** hochladen. Erweiterte Optionen (separate YouTube-Tags ≤ 500 Zeichen, Zeitplan, Thumbnail ≤ 2 MB, angepinnter Kommentar, Batch-Warteschlange) sind sauber eingeklappt. Im Tab *Verlauf & Statistik* stehen alle veröffentlichten Shorts mit Link & Live-Analytics.
* **Settings** (`Ctrl+6`) — 2 Tabs: *YouTube & Konto* (`client_secret.json` importieren, Google OAuth 2.0 Kanal verbinden, Standards) und *Vorlagen & Stile* (rein deutsche Hashtag-Gruppen, Titel-Vorlagen, YouTube-Keywords, Beschreibungen & Stil-Lernen).

### Connecting YouTube Data API v3 (OAuth 2.0)
1. Open [Google Cloud Console](https://console.cloud.google.com/) and create/select a project.
2. Enable **YouTube Data API v3** under *APIs & Services → Library*.
3. Configure the **OAuth consent screen** (*External*) and add your Google account under *Test Users*.
4. Create an **OAuth client ID** (*Application type: Desktop app*) under *APIs & Services → Credentials* and download `client_secret_*.json`.
5. In the app, open **Settings (`Ctrl+6`)** → **client_secret.json importieren…** → **YouTube-Kanal verbinden** and approve in Chrome. Credentials and tokens are encrypted with Windows DPAPI inside `runtime/secrets/` (gitignored).

### What your labels teach
Every label (window, terminal cards, JSON import, `main.py label`) feeds the discovery: the video's words count as good or bad terms for the keyword
learner, the non-generic hashtags of a **meme** become search candidates (a dropped one is revived), the keyword/hashtag/creator precision is
re-measured, weights and threshold are re-calibrated once ≥ 10 meme and ≥ 10 not-meme labels exist, and a small **taste model** (words, hashtags,
creator, format; naive Bayes) becomes the score component `taste`, so *new* videos are ranked by it from the start and every stored score is
recomputed. A label that **corrects** the algorithm counts 3× as much as one that only confirms it, and a video is scored without its own label.
The next `discover` searches the learned hashtags/keywords; `suggest` asks the AI for more terms from your verified memes. Nothing is deleted.

Everything is saved immediately in SQLite (`projects`, `sources`, `assets`, `search_queries`, `search_candidates`, `source_decisions`,
`overlay_layers`, `duplicate_checks`) and survives closing the window. Pyro videos are still only downloaded temporarily; **selected original
templates and your backgrounds are kept** in `library/` (gitignored) — please respect the copyright and terms of the platforms you download from.

Prefer a text file? Edit `review.label` in `results/latest.json`, then:

    python main.py import-labels                       # your labels feed creators, keyword precision, calibration
    python main.py calibrate --apply                   # (after >= 5 meme and >= 5 not_meme labels) learn weights/threshold from them

| Command | What it does |
|---|---|
| `discover [--creator U \| --keyword T \| --hashtag H \| --continuous]` | discovery, then analysis of the queue, then `results/latest.json` |
| `analyze [VIDEO \| --url URL] [--force] [--stale] [--skip-triage] [--limit N]` | download to temp, triage, OCR, AI analysis, **delete the video** |
| `ui` | the review window (needs PySide6-WebEngine, see requirements.txt) |
| `review [--min-score 70] [--status all]` / `inspect VIDEO` | terminal cards (interactive labelling) / everything about one video |
| `results` / `export [--out FILE]` / `import-labels [FILE]` | rewrite the JSON / CSV export / apply labels typed into the JSON |
| `label VIDEO meme\|not_meme\|footage\|unsure` | manual label (history kept, nothing deleted) |
| `suggest` | AI proposes new search terms from verified memes (experimental, precision-tracked) |
| `creators \| keywords \| hashtags \| top \| stats \| inspect-db \| db-restore` | reports, schema, backups |

`results/latest.json`: per video `score`, `auto_verdict` (meme / maybe / not_meme / **rejected_by_ai** / failed / not_analysed), `why[]`,
`on_screen_text[]` with start/end seconds, AI-corrected text, description, joke, categories, formats, humor, AI triage reason, cost, and `review`.

## Where files live
| What | Where | Lifetime |
|---|---|---|
| Pyro video during analysis (+ frames) | `<system temp>/pyro_factory_work/pyro_*` (Windows: `%TEMP%\pyro_factory_work`; change with `paths.temp`) | deleted right after each video, also on Ctrl+C/crash (stale ones swept at start) |
| Pyro video in the review/research window | **nowhere**: streamed through a local proxy; only if streaming fails: `…/pyro_factory_work/pyroui_*` | deleted when the window closes |
| Frames sent to the AI | memory only | gone when the window closes |
| Templates, backgrounds, thumbnails, renders | `library/` | kept (yours) |
| Database, logs / review file | `runtime/` / `results/latest.json` | kept |

## How it works
1. **Discovery**: monitored creators, keywords, hashtags (every discovery path is kept). Duplicates blocked by TikTok id and normalised URL.
2. **Metadata classifier** (free): caption + hashtags only. Generic tags (`#pyro #feuerwerk`) are never meme evidence; an empty caption with
   `#Meme/#MemeCut` from a fireworks account means "needs analysis".
3. **AI triage** (≈ $0.0002, Haiku 5.5): 3 frames + caption → "is this a German Pyro meme?". A confident **no** ends the analysis: no OCR, no
   full AI call. The row stays in the database as `rejected_by_ai` with the reason, so you can overrule it (`analyze VIDEO --force --skip-triage`).
4. **Temporal OCR**: adaptive frame sampling and scene cuts; text tracked across frames into observations (exact text, start/end, confidence,
   kind caption / scene_text / ui_text / watermark).
5. **AI analysis** (survivors only, ≈ $0.0006): description, formats, humor, references, joke explanation and the on-screen text re-read in correct German
   (OCR drops spaces). Labels outside `data/taxonomy.json` are only *proposed* for you.
6. **Score** = weighted mean of known components × topic gate, then caps (fireworks, german, meme, insider, visual, humor, text_overlay, creator,
   engagement). Unknown components are left out and lower the confidence. Stored per video and shown by `inspect`.
7. **Cleanup**: video and frames live in a temp dir removed in `finally` (exceptions, Ctrl+C, SIGTERM); stale dirs are swept at start-up.

No API key → everything still runs on OCR + rules (no triage, no AI description).

## Layout
    main.py                      entry point
    config.json / .env           overrides / secret key (.env is gitignored)
    pyro_factory/
      cli.py config.py db.py util.py analyzer.py
      data/        lexicon.json taxonomy.json examples.json   researched vocabulary, labels, real examples (with provenance)
      discovery/   engine connector keywords suggest
      video/       fetch (temp download + cleanup)  stream (watch without downloading)  frames (probing, cuts)  ocr (temporal OCR)
      ai/          client (OpenRouter)  tasks (triage, analysis, suggestions)
      scoring/     classifier scoring taste (learned from your labels)
      library/     assets (media library)  search (YouTube connector, queries)  identify (AI: frames -> queries, thumbnail ranking)
                   sources (duplicates, download)  projects  greenscreen
      ui/          window  research  composition  library_view  gallery  dialogs  player  youtube  widgets  tasks  data  theme (tokens + stylesheet)  components  icons  assets/
      review/      cards (terminal)  labels (+ calibration)  learning (what a label teaches)  results (JSON, CSV, import)  report
    tests/         python -m unittest discover -s tests -t .
    docs/          RESEARCH_REPORT.md  IMPLEMENTATION_REPORT.md  SAMPLE_REPORT.md  and the UI redesign set: PRODUCT_AND_ARCHITECTURE_ANALYSIS  CURRENT_UX_AUDIT  NEW_INFORMATION_ARCHITECTURE  DESIGN_SYSTEM  IMPLEMENTATION_SUMMARY  QA_AND_TEST_RESULTS  (+ screenshots/)
    runtime/       database, logs, lock (gitignored)        results/   latest.json (gitignored)        library/  your templates and backgrounds (gitignored)

## Researched vs learned
`data/lexicon.json` + `taxonomy.json` hold researched terms with provenance (`observed` / `background` / `hypothesis`). Learned and AI-suggested terms
live only in the database (`source='extracted'` / `'ai_suggested'`); a term is promoted only after several creators and real search precision.

## Existing databases
`db.connect` migrates additively (drops nothing), backs up first (`*.pre-discovery.bak`, `*.pre-v3.bak`), runs in one transaction; `db-restore` restores.
Rows from before this version keep `corpus='legacy'` and are excluded from statistics.
