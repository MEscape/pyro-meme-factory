# Implementation report

## 0. Situation found, and what I decided
The folder contained only `engine.py, connector.py, main.py, report.py, ocr.py, test_engine.py, config.json, README.md`. Those files import
`db, config, classifier, scoring, keywords, util`, and the README mentions `tests/` and a `pyro_factory.db`. **None of these existed** (no git, no copy under `C:\Users\L14`).
With your OK I **rebuilt the missing modules** from what the existing code and tests expect and then built the new features on top. Consequences:
* I never saw your real database. The migration is additive/defensive (adds what is missing, drops nothing), backs up first and runs in one transaction,
  but it is **only tested against databases I constructed**. Back up your own `pyro_factory.db` before first use.
* Classifier/scoring/keywords are *new code* with the old class names. The old 19-test suite passes against them (now `tests/test_discovery.py`).
* Following your last message I removed dead/legacy code: `ocr.py` (cover-image OCR), the audio-transcription stub (never installed/tested), the second
  config file, the legacy `ocr_text` parameter, the vision-specific naming; the key now lives in `.env`; the project is a package with one job per folder.
  Kept on purpose: the additive DB migration and `corpus='legacy'` marking (it protects data from your older version) and the `tiktokapi` connector (the only route to
  hashtag/keyword search; needs Playwright, **not testable here**).

## 1. What changed in this round (your message)
| You asked | Done |
|---|---|
| Use JEV as classifier; "not a Pyro meme" → discard directly | `ai/tasks.triage`: 4 frames + caption → verdict/confidence/kind/reason. A confident **no** (≥ 0.8) ends the analysis: no OCR, no full AI call. The row is **kept** as `rejected_by_ai` with the reason (you wanted reviewable history; override with `analyze VIDEO --force --skip-triage`). |
| Use JEV for more use cases | (1) triage, (2) full analysis incl. **re-reading the on-screen text in correct German** (OCR drops spaces), joke explanation, formats/humor/categories, (3) **search-term suggestions** from verified memes (`suggest`, automatic after runs; experimental, precision-tracked). Default model was `typesafe/jev-router` with Haiku as fallback; **since round 3 the default is `anthropic/claude-haiku-5.5` and JEV the fallback** (see 1d). JEV accepts video/audio too: sending the whole clip instead of frames and getting speech for free is a possible next step, not done. |
| API key in `.env` | `.env` created (copied from media-house, gitignored, mode 600), `.env.example`, auto-loaded; real environment variables win; key never logged/stored. |
| JSON of all results after each run | `results/latest.json` is rewritten after every `discover`/`analyze`/`import-labels`. `review.label` can be typed into it; `python main.py import-labels` applies the labels. |
| Clean folders/code, no legacy | package layout (see README), shared helpers, tests split by topic, pyflakes/vulture clean. |

## 1b. Review window (`python main.py ui`, page "Review")
PySide6. Ranked list, filters, TikTok video, verdict, AI-read text, joke, chips, score bars with evidence, **overlay text over time** (click seeks, rows
showing now are highlighted), AI triage reason/cost. Keys M/N/F/U label (via `set_label`, history kept) and jump on.
* **Video:** downloaded on demand into a private `pyroui_*` temp folder (H.264 preferred, a few cached for paging, all deleted on close/Ctrl+C/SIGTERM)
  and played with QtMultimedia. **TikTok's embedded player was tried and does not work:** pip's Qt WebEngine cannot decode H.264/H.265 (verified here:
  `canPlayType` empty, TikTok reports SERVER_ERROR 2001). If the download fails the pane shows TikTok's public cover image (oEmbed, memory only), the reason and
  "Open on TikTok". Playback of a real TikTok video (HEVC 1080p) was verified here with QtMultimedia's bundled FFmpeg: 92 frames decoded, no errors.
* **Overlay vs background text:** `results.overlay_timeline` takes WHAT the overlay says from the AI-read text and WHEN from the OCR observations that are
  contained in that text (>= 75 % of their characters); the boxes of those observations give the text position. Without AI text it falls back to the OCR
  `caption` kind (a geometric heuristic that mislabels some background text). Checked on the real 45 videos by reading the output, not measured.

## 1c. Research studio (pages "Research", "Composition", "Library")
Your request: interactively find the original template of each Pyro meme, keep it in a personal library, preview the Pyro text over it, decide
greenscreen and assign a background. Built on the existing SQLite/Python architecture (`pyro_factory/library/` = logic, `pyro_factory/ui/` = Qt).
* **Schema v4** (additive, backed up first, `*.pre-v4.bak`): `projects` (one per Pyro meme; review status, source, greenscreen NULL/0/1 + the
  suggestion fraction, background asset + timestamp, AI template guess), `sources` (platform id, normalised URL, thumbnail hash, video fingerprint, file asset,
  download status/error), `assets` (kind, relative path, hash, size, dimensions, duration, thumbnail link; unique per content hash and kind),
  `search_queries`, `search_candidates`, `source_decisions` (selected/incorrect/uncertain per project and video), `overlay_layers` (original text and
  your correction side by side), `duplicate_checks`. One template can serve many memes, one background many projects.
* **Search:** `search.py` with a replaceable connector (`YouTubeSearch` = yt-dlp `ytsearch`, no key, no login). Automatic queries from the AI (JEV; names a template
  only if it recognises one, "unknown" is allowed; stored as an estimate) plus rule queries from the analysis' unverified reference, overlay text and
  description. Every query and result is stored; old searches can be reopened. The candidate score is a **text/rank estimate** (query-word overlap 60 %,
  clip length 15 %, rank 25 %) with its reasons printed; it is not a visual comparison. Nothing is ever confirmed automatically.
* **Duplicates before download:** platform id, normalised URL (youtu.be/shorts/embed/playlist variants), same title+channel, thumbnail perceptual hash;
  after download the video fingerprint (8 frames, order-independent). *Duplicate* -> "THIS VIDEO ALREADY EXISTS" with the existing entry and the reasons;
  *similar* -> side-by-side dialog, nothing merged unless you choose "use the existing entry".
* **Acquisition:** files go to `library/.incoming/` and are moved into `library/<templates|backgrounds|thumbs>/<hash>/` atomically, then the row is written.
  Refused/removed videos keep the link as `link_only` with the reason and a retry button; exceptions mark `failed`; Ctrl+C marks `interrupted`;
  the window repairs leftovers from a hard kill at start-up (`assets.recover`).
* **Composition:** QtMultimedia video with the layers as outlined text items shown at their detected time/position; text edits are saved as corrections
  (`original_text` is never modified; "Restore original text" per layer); frame strip; greenscreen checkbox with a colour-analysis suggestion; background
  gallery with search, type filter, upload (images and videos), thumbnails, metadata, duplicate-by-hash reuse. Turning greenscreen off removes the assignment.
* **Verified for real (WSL, network):** YouTube search through yt-dlp (real results, thumbnails), the embedded YouTube preview playing inside Qt WebEngine
  (needs the base-URL page; a direct load gives YouTube error 153), a real download of a 103 s clip (53 MB, 1080p H.264) into the library, the duplicate
  detection of the same video afterwards, the composition view with the downloaded clip and its frame strip, upload of an image and a video background.
* **Tests:** `tests/test_library.py` (assets, hash dedupe, search/history, queries, duplicates by id/URL/title/thumbnail/video content, acquisition incl.
  link-only/failed/interrupted/recovery, projects, corrections, greenscreen, backgrounds, migration v3 -> v4) and `tests/test_studio.py` (offscreen Qt flows
  with a fake connector and downloader: auto search, query changes, history, decisions across a restart, add to library, duplicate dialog, link-only + retry,
  layer edits, greenscreen/background persistence across a restart, identical upload reuse, recovery). All synthetic: they test mechanics, not match quality.
* **Not verified / limits:**
  * Whether the right original is found: with real data the search sometimes returns nothing for long queries (the prompt now asks for <= 6 words) and the AI
    often cannot name the template; the first real run found the Breaking Bad shopping clip that matches the AI's guess ("Hank Schrader") only because the
    guess was specific. No accuracy is claimed.
  * (Fixed in round 3: templates now have sound, see 1d.)
  * Original background / foreground-subject detection, greenscreen removal and any rendering are **not implemented** (as requested for this stage).
  * Text positions come from the Pyro video's frame; on a template with a different aspect ratio they are approximate.
  * Windows look, high-DPI and the YouTube preview on your machine are unverified; QtWebEngine needs `PySide6-WebEngine`, playback needs `PySide6-Addons`.

## 1d. Faster review, learning from labels, smarter research (round 3)
* **Streaming instead of download-first** (`video/stream.py`, `ui/player.py`): yt-dlp resolves the direct file address (≈ 1.2 s, no download), a local range proxy
  on 127.0.0.1 forwards the player's range requests with TikTok's headers and cookies (Qt's player cannot send them), playback starts with the first bytes and
  nothing is written to disk. The next two videos are resolved in advance. If the player refuses a stream, the video is downloaded instead (old path).
  *Verified for real:* a TikTok clip played and seeked through the proxy in QtMultimedia; address lookup 1.3 s; the CDN honours ranges (206).
* **The "416 Range Not Satisfiable" video** was a TikTok **photo slideshow**: yt-dlp offers only its sound (a 10 s mp3), the old download chain tried to fetch it.
  Now detected before downloading (`fetch.check_has_video`) and shown as "this post has no video (a TikTok photo slideshow)" with the cover.
* **Limits fixed:** library downloads allow 1000 MB / 60 min (was 250 MB / 15 min); YouTube templates now come **with sound**: `requirements.txt` adds `deno` (JS runtime
  for yt-dlp's YouTube player code) and `imageio-ffmpeg` (merges video + audio into one H.264/AAC mp4); `fetch.tool_options()` finds them next to the Python even if
  the venv is not activated, and a single-file fallback format is used if no ffmpeg exists. *Verified for real:* a YouTube clip downloaded as h264 + aac in 4.8 s.
  Terms of service are not enforced beyond what you add by hand (your decision).
* **Learning from labels** (`review/learning.py`, `scoring/taste.py`, hooked into `labels.set_label`, so window, terminal, JSON import and CLI all learn):
  terms (good/bad, corrections count 3×, first label only), hashtags of memes become candidates (dropped ones revive), precision/creator scores re-measured,
  automatic re-calibration at ≥ 10 + 10 labels, and a naive-Bayes **taste** component (words, hashtags, creator, format; leave-one-out for the video's own label)
  that ranks new videos from the start; all stored scores are recomputed (`learning.rescore`). The window shows what changed in the status line.
  *Measured on your 44 labels* (24 meme / 20 not): leave-one-out taste is right for 39 of 44, the old rule score for 37 of 44. Small sample, 2–3 creators: the creator
  feature probably does much of the work; do not read this as general accuracy.
* **Research:** the AI (`ai.research.model` = Haiku 5.5, ≈ 0.04 ct per call; JEV stays for triage/analysis) now **sees frames** of the meme (`library/identify.py`), the first
  three queries are searched together and merged, and a second call compares all result thumbnails with the frames ("look-alike" estimate, backdrop and text ignored) and
  sorts the cards. Every query ends in "meme" (+ meme switch), suggestions are chips, a decision is taken back by clicking it again, the best card loads automatically.
  *Real findings (for the boy-with-phone meme):* Haiku **declines to name a person from a face**, so `template_guess` stays "unknown" and generic queries never reach
  "Hasbulla Recording With His Phone"; the ranking, however, put the four Hasbulla green-screen clips on top (0.90 / 0.85 / 0.75 / 0.50, everything else ≤ 0.10) when they
  were in the pool, after I told it to ignore the fireworks backdrop (the first prompt rated them all ≤ 0.05). **So: it ranks what the search finds; it cannot invent the name.**
  A web-search model (OpenRouter web plugin, 1.2 ct) was tried and did not help (it searched the German caption), so there is none. When you know the name, typing it is still the fastest path.
* **Model choice, measured** (same frames and prompts, 3 real memes, `analyze` + `triage`): Haiku 5.5 $0.00065 / $0.00025 per call (4-6 s), the JEV router $0.0100 / $0.0028
  (10-23 s; it routed to something far more expensive than the $0.0006 I measured in round 2). Text reading, description and verdict were equivalent (JEV 3/3, Haiku 3/3 on the
  overlay text; Haiku's `is_meme` is a little less extreme: 0.8-0.95 vs 0.98-1.0). Default `ai.model` is now Haiku 5.5, JEV is the fallback. n = 3: this is a cost/latency
  finding, not a quality ranking; the price of the router can change, re-measure before switching back.
* Schema v5 (additive): `search_candidates.ai_match/ai_reason`, `search_queries.also_queries/note`.

## 1e. Composition studio and rendering (round 4)
* **Rendering is now in scope** (you asked for it; the earlier "no rendering" rule is lifted). `render/text.py` (meme text: bold, outlined, wraps within 88 % of the width,
  starts at 4.8 % of the frame height and shrinks when the block would exceed 26 % of the height, breaks over-long words), `render/compose.py` (one frame: template
  filled/fitted into 9:16, optional greenscreen key over an image/looping video/checkerboard, text layers), `render/export.py` (frames -> ffmpeg pipe -> H.264 + template
  audio, `.part` file renamed on success, cancel removes it). The Composition preview calls the same `Compositor` at 405x720, so preview = render (≈ 7 ms/frame preview,
  ≈ 35 ms/frame at 1080x1920 on this machine).
* **Greenscreen key** = soft "difference key": a pixel is transparent when it is clearly greener than its red/blue (ramp 25-75), edges feathered, green spill clamped.
  Verified on synthetic green only; real footage with uneven lighting, shadows or green clothing may need a better key (an adjustable threshold is the obvious next step).
* UI: the render card is pinned below the scrolling settings; toggling greenscreen, choosing/uploading a background, editing text, position, size or fit redraws at once.
  Schema v6 (additive): `projects.fit_mode/text_position/text_scale`, table `renders`.
* **Round 5 (placement, sound):** the meme's size/position replace the old fill/fit switch: `scale` (1 = fills the frame), `dx`/`dy` (fractions of the frame), drawn with one
  affine warp (`compose.transform`); `compose.auto_transform` picks them (a ≈ 9:16 clip: 1/0/0; other shapes: whole picture, scale ≈ 0.32 for 16:9 on blurred edges; greenscreen:
  union of the non-green pixels over 8 frames, scaled to 96 % of the frame, centred, standing on the bottom edge when the subject reaches the bottom of the source). It stays
  automatic (`meme_auto`) and is recomputed when greenscreen changes until you drag, wheel or slide; a manual placement is never overwritten. Verified on synthetic subjects
  (centred within 6 %, bottom within 5 %); a real clip I tried was a montage of several scenes, so the key found no single subject and left it at 100 %.
  Sound: `mute_template` (default on = audible), `mute_background` (default muted), preview through QMediaPlayer, render mixes the unmuted ones (`amix`, background looped).
  The "ready" button was removed: it only set a status flag; a finished render now sets *ready* itself. Schema v6 columns: `meme_scale/dx/dy/auto`, `mute_template/background`
  (the interim `fit_mode` column is gone).
* **Round 6 (snapping, background and text placement):** `render/snap.py` (a box snaps by left/centre/right and top/centre/bottom to the frame edges, centre and thirds -
  texts to a 6 % margin, centre and thirds - within 2.2 % of the frame; Alt = off); the drag keeps the raw (unsnapped) position separately so it can leave a snap again.
  `Compositor.meme_box/bg_box/text_boxes` give the boxes (meme = keyed subject box with greenscreen, else the picture) for snapping and for grabbing a text directly.
  The background has its own `bg_scale/bg_dx/bg_dy` (a new background starts filling the frame), every text layer its own `pos_x/pos_y` (NULL = automatic; a manual
  position beats the position setting). Not done: snapping while scaling, rotation, snapping to other objects' edges (only the frame), per-text size.
* **Round 7 (finding memes from the window, review tabs):** `ui/discover.py` runs discovery + analysis in a background thread (progress, stop, same lock file as the CLI);
  automatic start when no unlabelled likely video is left (`ui.auto_discover`, rate-limited by `last_discover_at`). Review tabs: Likely (default: meme + maybe + anything you
  labelled meme) / Meme / Maybe / Not meme / AI-rejected / Other / All. Bug fixed: the tab numbers were computed once over all videos and ignored the status, search and
  score filters; they are now recomputed on every filter change and after every label. Why rejected videos exist at all: the AI can only judge frames, so the video is
  fetched once (temporary) and judged (~0.03 ct); a rejected row is kept so that you can overrule it and so it is not found and analysed again.
* **Round 8 (undo/redo, one set of controls, text grabbing):** `projects.snapshot/restore` capture everything the composition changes (greenscreen, background, meme/background
  placement, sound, text preset, every text's text/position/size); `CompositionPage._checkpoint` takes one before each change (changes of the same kind within 0.6 s, i.e. a slider,
  scrub or wheel, and a whole mouse drag, are one step; 100 steps, cleared when another meme opens). `ui/composition_widgets.py`: `PlacementBox` (Size slider + Size / X / Y
  `ScrubSpin` fields: arrows, typing, press-and-drag up/down, Shift = x0.1) used by meme, background and text; X / Y are the box centre in % of the frame. Text size is now **per text**
  (`overlay_layers.scale`; the old project-wide `text_scale` is gone). **Why the meme could not be dragged:** a press anywhere inside a text's bounding box (up to 88 % x 26 % of the
  frame, several at once) grabbed the text; `Compositor.text_at` now tests the letters' pixels (+3 px). **Reset**: one button per object, back to the initial state (text: position
  *and* size). Not done: undo for rendering/uploads (an uploaded background stays in the library), multi-select.
* **Round 9 (music, volumes, preparing the template, background removal):**
  * **Audio:** library asset kind `audio` (mp3 wav m4a aac ogg flac opus wma; length read from ffmpeg, stored once by content hash, upload in the composition and the Library page);
    per project `music_asset_id`, `vol_template/background/music` (0-200 %) and a mute switch each (`mute_music` new). `export.audio_mix` -> `Track(role, path, volume)`, `audio_filter` builds
    `volume=` per input, the music gets `afade` out over the last second, several tracks go through `amix` + `volume=n` + `alimiter`; every audio input is looped (`-stream_loop -1`) and the
    output is cut with `-t`. Verified: 0.25 = -12 dB and 2.0 = +6 dB (volumedetect), a 1 s song does not shorten a 2 s render. The preview cannot amplify (Qt volume <= 1).
  * **Prepare before persisting:** `sources.stage()` (duplicate check + download into `library/.incoming/<id>`, no database row) -> `ui/prepare.py` dialog -> `sources.commit()` (cut with
    ffmpeg, frame-accurate re-encode CRF 17; background removal; import the files; insert the row; link) / `discard()`. `add_to_library()` = stage + commit of the whole video. Sections are
    their own source rows (`sources.section_start/end`, unique index `ux_sources_section` replaces `ux_sources_platform_id`, `normalized_url` gets `#t=start-end`); a failed download
    still leaves a `link_only` row, an interrupted one `interrupted` (as before).
  * **Background removal:** `library/cutout.py` (rembg; models u2netp 5 MB / silueta 44 MB / isnet 170 MB, downloaded to ~/.rembg on first use, so the first run needs the internet).
    Result = a grey **mask video** at <= 384 px and <= 15 fps, same length as the template file, stored as asset `cutout_mask` and linked via `sources.cutout_asset_id` (so it is reusable
    by every project on that template; `projects.use_cutout` switches it). `Compositor` uses it like the greenscreen key (`Plan.mask`, `Plan.keyed`); `subject_bbox`/`auto_transform`
    work from the mask. *Measured here:* 4 s of 1080p -> 48 masks in 38 s with u2netp (about 0.8 s per mask on this PC, incl. model load), i.e. a 15 s section takes about 3 min;
    the mask quality was only inspected on a greenscreen clip (clean outline); real, busy backgrounds are untested and the fast model will be rough on them (use *Better*).
  * Fixed on the way: dialogs had no dark background (invisible text); `db.migrate` took a write lock on every connection, which made a background job fail with "database is locked"
    while the window wrote (now it returns at once when the schema is current); `Background` retries a locked database.
  * Not done: re-trimming a template that is already in the library (only at adding time), mask editing / refinement, per-frame mask fixes, music start offset, cross-fades.
* **Round 10 (meme length, text timing, following objects, own memes, done / discard):**
  * `projects.trim_start/trim_end` = the part of the template the meme uses; `Compositor` runs from `t0` to `t1` (`duration` = the meme's length; mask, template and the meme's sound
    use template time `t0 + t`, the background loops on video time, the music follows via `-t`, the meme's sound gets `-ss t0`). Texts keep their times (seconds of the finished video).
  * `ui/composition_widgets.TextTimeline` (bars per text, edge/body drag, click to seek) + From/To fields; times are saved with `set_layer_span` (not a text correction).
  * **Following:** `library/tracking.py`. `candidates()` = connected components of the cut-out mask / greenscreen alpha (main subject, upper third = "head") and of the frame difference
    around the playhead ("moving part"), plus the picture centre; deduplicated by IoU, labelled "probably". There is **no object-recognition model**, so the label is a heuristic, not a
    detection of "hand" or "person". `track_object()` = Lucas-Kanade flow of the region's corner points at 15 fps, forwards and backwards from the chosen moment, re-detecting points when
    fewer than 12 survive; stored in `text_tracks` (template time, x, y as picture fractions); `Compositor._shift` moves the text by the object's displacement x the meme's current scale.
    *Verified on a synthetic textured square:* within 3 % of the true position before and after the chosen moment. Real footage (blur, occlusion, flat regions) is untested; a region with
    too few corners falls back to staying put.
  * **Grabbing by pixels:** `Compositor.object_at()` (letters > meme where `last_alpha` is opaque > background) drives both the hover outline and the press, so a selected background no longer
    hides the meme under the cursor.
  * **Own memes:** `projects.own=1` rows with `meme_id = own:<id>` and a `title`; `projects.own_record()` makes them look like discovered memes to the Research list and the composition. Texts can be
    added / deleted (`add_layer`, `delete_layer`); the undo snapshot now holds every text (also which ones exist) and its track. **Done / discarded** are project statuses (`HIDDEN`); the Research
    filter *Active* is the default.
  * Not done: automatic detection of *named* objects (hand, face) needs a model download and a new dependency; per-text easing / smoothing of the track; tracking through scene cuts.
* **Round 11 (clip sequence, honest text position, original-text movement, revalidation):**
  * **Sequence:** table `clips` (schema v9; no rows = the meme alone, so older projects are unchanged), `projects.fade_sec/fade_in/fade_out`. `Plan.clips` -> `Compositor.segments`
    (meme / image / video, each with start, duration, own reader); `duration` is the sum; `meme_start`, `meme_duration`, `meme_time(t)`. Fade = brightness factor near the clip edges
    (no overlap, so joins go through black); texts are drawn on top and keep their times over the global length. `export.audio_mix` places the meme's, the background's and each video
    clip's sound with `adelay` / `-ss` / `-t`; the music loops over everything. The meme's background (and the Background card) only exist when `Plan.keyed`.
  * UI: `SequenceStrip`, `ui/add_clip.py`, the clip card (Size/X/Y, from/to or seconds, sound), `_follow_playhead`, "span the selected clip", segments in the `TextTimeline`, preview
    sound entries that start / stop with the playhead (`_update_sound`). All clip edits are undoable (`snapshot` holds the clips; restoring a state with no texts / no clips used to
    keep them because `NOT IN ()` matched nothing - fixed, test `TestSnapshotsWithNothingLeft`).
  * **Text position, honestly:** before this round the text got only the mean centre-y of the OCR box (x was always centred) and a moving original text lost its path. Now: schema v10,
    `ocr_observations.path_json` (positions of text that moved > 3 % of the frame, <= 40 points), `overlay_layers.motion_json/use_motion` (copied at project creation, relative to the
    appearance time), `library/textmotion.measure()` (re-reads the streamed Pyro video with OCR, picks the block that reads like the text, smooths, drops it if it did not move),
    `Compositor._shift` follows the path, `Layer.anchor_x` gives the horizontal centre. The motion is ignored when a preset (top / middle / bottom) is chosen.
    *Limits:* a text as wide as the frame cannot slide sideways (its box is clamped); the six real texts I measured did not move, so **moving real text is verified only with synthetic
    sliding text** (real OCR on it works); measuring takes ~0.7 s per frame read (20-30 s per text).
  * **Revalidation in increments** (each module on its own, all green): db 4, video 4, classification 8, analyzer 22, ai 10, discovery 19, review 9, learning 12, library 53, render 23,
    tracking 24, ui 15, studio 52 = 255. Real checks: the old v6 database migrated to v10 with all 45 memes / 587 observations kept; real TikTok streamed + real OCR through the proxy
    (6 texts); real 1080p library templates rendered with a sequence (meme 14.58 s + image 2 s -> 16.57 s file with audio) - **this found a real bug**: a 60 fps source rendered at
    30 fps seeked on every frame (0.27 s per frame); `Reader` now decodes forward for short jumps (30 frames 8.1 s -> 0.5 s, test `TestReader`).
  * Not done: cross-dissolves, a clip's own start offset for audio other than trimming, tracking real moving objects on real footage (still only validated on synthetic data).
* Tests: `tests/test_render.py` (text fitting, key, compositor, real ffmpeg render incl. audio, cancel) and the composition tests in `test_studio` (live feedback, options,
  render progress + stored file, cancel). Limits: no audio mixing or music, no per-layer styling/animation, the text box position is the detected one (or top/middle/bottom).

## 2. Real-world findings from this round (details in `docs/SAMPLE_REPORT.md`)
* JEV works with the same prompts: ≈ $0.0003 per triage, ≈ $0.0006 per full analysis; output quality at least as good as Haiku on the one video I compared (it correctly flagged the cut-out).
* **Triage had false rejections.** 2 of the first 8 rejections were genuine memes by the reference creator (the AI read a wall of firework boxes as "DVD shelves"; called a dancing-Elmo countdown "just a countdown").
  Fix: better prompt, 4 frames at 640 px, and a safety net (a "no" cannot discard a video whose metadata still says `#Meme/#MemeCut`). I only know the rate because I had watched those videos; **the true false-rejection rate is unknown** until you label the rejected rows.
* **Recall gap fixed:** videos from monitored creators without fireworks words in the caption (e.g. "Wer erinnert sich") were never queued. They are queued now; triage is cheap enough.
* Model flakiness in real answers (string instead of list; `is_meme: 0` beside a correct joke explanation) is now handled and tested.
* Real SIGTERM during a batch: video marked `interrupted`, no temp dir left, lock released, next run resumed it.

## 3. Verified, and how (`python -m unittest discover -s tests -t .` — 255 tests, all passing at the end of round 11; the offscreen-Qt tests (studio, ui) need the Qt system libraries)
| Requirement | Test | Data |
|---|---|---|
| Whole pipeline, derived data only | `test_analyzer.TestPipeline` | synthetic video, fake AI |
| Changing text, timestamps, brief text, adaptive OCR, cuts | `test_video` | **synthetic**: boundaries ±0.6 s, a 0.7 s flash found |
| AI triage: reject early, keep row, skip OCR/analysis; overrule by metadata; AI failure never blocks | `test_analyzer.TestTriage` | fake AI |
| Duplicate prevention (id, normalised URL, unique index) | `test_analyzer.TestReuploadAndDuplicates` | synthetic rows |
| Cleanup: success, download error, corrupt file, OCR exception, `KeyboardInterrupt`, stale-dir sweep after "SIGKILL" | `test_analyzer.TestCleanupAndInterruption` | synthetic (+ one real SIGTERM, see above) |
| Cache, stale re-analysis, failed-AI retry | `TestPipeline`, `TestStale` | fake AI |
| Classification vs labelled examples | `test_classification` | real texts, **but the rules were written while looking at them** |
| Ordinary footage rejected | `test_held_out_ordinary_footage_is_rejected` | 15 real YouTube titles not used for rules (labelled by title only) |
| German-only rule; unknown language is not a penalty | `test_classification` | synthetic strings |
| AI client: model, fallback, key scrubbing, truncation/garbage answers, taxonomy validation | `test_ai` | fake HTTP |
| Term suggestions: threshold, cooldown, no duplicates | `test_ai.TestSuggestTerms` | fake AI |
| Migration/recovery: legacy DB, old schema, failed migration rolls back, corrupt file + restore | `test_db` | constructed DBs |
| JSON results, label import, CLI round trip, calibration | `test_review` | synthetic labels (mechanics only) |
| Real pyro memes, end to end | `docs/SAMPLE_REPORT.md` | **real**: 2 creators, ~45 videos, JEV |

**Not established:** real-world precision/recall (there are 0 human labels), OCR accuracy in general, caption-vs-scene-text accuracy, brief-text detection on busy real footage
(edge-density heuristic; verified on a synthetic flash only, cost-bounded at 6 extra OCR calls), re-upload detection on real re-uploads, the `tiktokapi` connector, hashtag/keyword discovery
against live TikTok (blocked for yt-dlp; creator pages work), YouTube, Windows-native Python, your real DB.

## 4. Known weaknesses
* OCR drops spaces and may merge a product label into a caption line; use `on_screen_text_ai` for reading, raw OCR for timestamps.
* The final score can disagree with triage ("yes" but capped `not_meme`) on borderline reaction/product clips; those need your labels.
* Picture-only memes (fireworks only in photos) are found only through the AI (documented in a test).
* Re-upload detection requires all sampled frames to match within 5 bits: edited re-uploads and shared-template memes are intentionally not linked.
* AI identity claims ("possibly …") are never verified; they are listed as `references_unverified`.
* Cost numbers are per latest analysis (re-analysis overwrites the row's cost).
