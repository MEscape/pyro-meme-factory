# UI/UX refinement — summary (phase 2)

Same stack, same data, same backend. Everything below is implemented in the running application (`pyro_factory/ui/`), not proposed.

## Before → after

| | Before (phase 1) | After |
|---|---|---|
| Compose, greenscreen on, no background | ![](screenshots/p2_before_1280_c_compose_green_nobg.png) | ![](screenshots/p2_after_1280_c_compose_green_nobg.png) |
| Compose, normal | ![](screenshots/p2_before_1280_c_compose.png) | ![](screenshots/p2_after_1280_c_compose.png) |
| Review (work to do) | ![](screenshots/p2_before_1280_a_review.png) | ![](screenshots/p2_after_1280_a_review.png) |
| Research | ![](screenshots/p2_before_1280_b_research.png) | ![](screenshots/p2_after_1280_b_research.png) |
| Library → Music (empty) | ![](screenshots/p2_before_1280_d_library_music.png) | `p2_after_1280_d_library_music.png` |
| New-meme dialog | ![](screenshots/p2_before_1280_e_dialog_new_meme.png) | `p2_after_1280_e_dialog_new_meme.png` |
| Other sizes | — | `p2_after_1180x680_*`, `p2_after_1440x900_*`, `p2_after_1920x1080_*`, `p2_after_2560x1440_*` |
| New user (empty DB) | — | `p2_after_empty_*` |

## What changed and why

**1. The interface now says what to do next.** A `NextStep` banner on Compose and Research states where the meme stands and offers the action: key the green? choose a background; rendering (with cancel); rendered (open the video, mark as done); click a result / add “…” to your library / open in Compose. The post-render modal pop-up is gone. Review offers *Research this meme →* for a video you called a meme. *Why:* NN/g visibility of system status; users cannot decide what to do without it.

**2. Absent instead of disabled.** *Add to library*, *More candidates*, *No match found*, *Open composition* and *Mark as done* appear only when they apply. *Render video* stays visible (users look for it there), with the banner explaining why when it is blocked.

**3. Progressive disclosure in Compose.** The first screen holds text, the meme's placement and the greenscreen decision. *When the text is shown*, *Position, movement and following*, *Meme length*, *Clips* and *Sound* are folded; *Clips* opens itself when the meme has several clips. The text table is as tall as its rows.

**4. A distinct, calmer identity.** Ember accent for action and selection only; blue reserved for information; cards lose their borders; a firework-burst mark; an accent bar on the current page; footage label moved to teal so orange means one thing.

**5. Layout that fits.** The minimum window is 1180×680 and every page now fits it — enforced by a test that shows the window at that size. Fixed: overlapping canvas and play bar in Compose, clipped detail text in Review, overlapping players and clipped chips in Research, sideways scroll bar in the Review list, over-long reading lines at 2560 px (detail column capped at 980 px). The Review header lost its refresh icon.

**6. Dialogs.** Never smaller than their content (no clipped buttons), the primary action last, Cancel as a ghost button, titles in the page-title style, copy fixed (the add-clip dialog no longer talks about "backgrounds" and "the composition").

**7. Empty and error states.** Library galleries (Backgrounds, Music) have empty states with an Upload action; the video-load error has a human headline with the technical reason underneath in small type.

**8. Accessibility.** Contrast measured and fixed (faint text 3.7 → 5.1:1; field outlines 1.7 → 3.1:1); navigation and the tab buttons reachable with Tab (no ring left behind by a mouse click), keyboard starts in the list, explicit tab order, accessible names on every icon-only control and field (a test enforces it), hit areas ≥ 24 px (measured).

## Workflows improved

Review → Research is now connected from the place where it starts. Research: a four-state flow with one stated next step. Compose: entry resumes the latest meme; the blocking step (background) is reachable from the banner; the finish is a banner, not a pop-up. Detail in `WORKFLOW_REFINEMENT.md`.

## Modules simplified

No page removed. Dead and premature controls hidden until relevant; rare Compose controls folded; Library kept but reviewed and reasoned (`PRODUCT_SIMPLIFICATION_AND_MODULE_AUDIT.md`).

## Files

New: `ui/components.py` additions (`NextStep`, `fit_dialog`), icon `spark`. Edited: `ui/theme.py`, `window.py`, `composition.py`, `research.py`, `gallery.py`, `library_view.py`, `player.py`, `widgets.py`, `new_meme.py`, `add_clip.py`, `dialogs.py`, `prepare.py`, `composition_widgets.py`. Tests: `tests/test_ui.py` (+3), `tests/test_studio.py` (the render-finished test now asserts the banner; one banner assertion added).

## Limitations that remain

* Compose's side column still scrolls at 1280×720 (three always-needed groups plus the banner exceed one screen); the banner points at what is missing.
* Not run with a real screen reader, on Windows, with Segoe UI, at 125–150 % scaling, with real video playback, or with a real discovery run; all rendering was offscreen under WSL (DejaVu Sans, wider than Segoe UI).
* No light or high-contrast theme; the focus ring is a 1 px border (WCAG 2.4.13 AAA asks for more).
* *Prepare* and *New meme* remain single dialogs on purpose.
* Painter-drawn colours in the Compose canvas widgets are literals.
* No usability session with the owner was held; decisions rest on heuristics, cited guidance and scenario walk-throughs and should be confirmed in use.
