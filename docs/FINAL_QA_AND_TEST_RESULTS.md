# Final QA and test results (phase 2, 2026-11-22)

## Environment and what it cannot show

WSL2, Python 3.14, PySide6 6.12, offscreen Qt, WebEngine / Multimedia libraries from a temp folder. Fonts fall back to DejaVu Sans (wider than Windows' Segoe UI), so text-fitting results are conservative. **Not tested:** Windows, Segoe UI, DPI scaling 125–150 %, a screen reader, real video playback (the player shows its error state because the test environment is offline), a real discovery run, a real YouTube download in the new flows.

## Automated tests

| Run | Result |
|---|---|
| `tests.test_ui tests.test_studio tests.test_library tests.test_tracking` — final, after all code changes except one test assertion | **155 tests, OK** (778 s) |
| `test_render_can_be_cancelled…` after adding the "running render → banner offers *Cancel render*" assertion | OK |
| Backend suites (`test_ai`, `test_analyzer`, `test_db`, `test_render`, …) | not re-run: no backend file was touched |

Test changes this round: **+3** in `test_ui.py` (every page fits the minimum window with the window shown at that size; no text-less button or placeholder-only field lacks an accessible name; the *Research this meme →* action appears only for a video called a meme and leads to Research), the render-finished test now asserts the banner flow instead of a pop-up, and two banner assertions were added in `test_studio.py`.

**A test caught a real problem:** the first version of the "fits the minimum window" test failed (Compose demanded 591 px of height where 566 were available) — because the page reacts to its real size, the test must show the window. With the window shown it passes; the screenshot at 1180×680 confirms no overlap.

## Measurements

* **Contrast** (WCAG formula): listed in `DESIGN_SYSTEM_REFINEMENT.md`; two pairs stay under 4.5:1 (faint text on CARD 4.4, red on CARD 4.3) and are limited to disabled or bold short labels.
* **Target size:** script scan of visible push buttons, combo boxes, fields and spin boxes at 1280×720 on Review, Research, Compose and Library. First pass found *disclosure headers* (17 px), *link buttons* (20 px) and *suggestion chips* (20 px) under 24 px; fixed; second pass: none (only the inner line edit of spin boxes reports 20 px, inside a 30 px control).

## Window sizes

| Size | Review | Research | Compose | Library | Dialogs |
|---|---|---|---|---|---|
| 1180×680 (minimum) | fits | fits (one result card visible; the rest scrolls) | fits (frame strip, note and long hint dropped) | fits | — |
| 1280×720 | fits | fits | fits (side column scrolls) | fits | New meme and Add clip fit their content |
| 1440×900 | fits | — | fits | — | — |
| 1920×1080 | fits | fits | fits | — | — |
| 2560×1440 | fits (detail capped at 980 px) | — | fits | — | — |

"—" = not captured at that size; every page was captured at 1180×680, 1280×720 and 1920×1080 (`screenshots/p2_after_*`), Review and Compose also at 1440×900 and 2560×1440.

## Scenarios

| | Scenario | How it was checked | Result |
|---|---|---|---|
| **A** | New user, empty database | rendered all four pages (`p2_after_empty_*`) | Each page says what is missing and offers one action (*Find new memes*, *Go to Review*, *Go to Research*, *Upload…*); no blank screen |
| **B** | Normal workflow: label → research → compose → render | tests (labelling, Research flow, add to library, render, banner, mark as done) + screenshots | Passes; *Research this meme →* connects Review to Research; Compose opens the latest meme |
| **C** | Missing information | greenscreen on without background (screenshot + test); meme without template (test); no videos / nothing matching (tests) | Banner states what is missing with the action (**Choose a background**); empty states name the reason |
| **D** | Processing state | running render: button and banner offer only *Cancel render* (test); discovery: button becomes *Stop searching*, status line shows progress (existing test) | Only relevant actions shown |
| **E** | Completed workflow | render finished → banner *Open video* / *Mark as done* (test) | Next step obvious; no modal |
| **F** | Error state | video that cannot be loaded (screenshot): human headline + reason + *Try again* / *Open on TikTok*; search failure toast (code path, `notify(... "error")`); render failure text under the Render card | Recovery path shown. The render-failure and search-failure paths were not re-exercised this round |
| **G** | Different window sizes | table above | Usable and balanced; Compose's side column scrolls at ≤ 1280×720 |

## Defects found by looking and fixed this round (selection)

Overlapping canvas and play bar at the minimum size; clipped detail text; overlapping players and clipped query chip in Research; clipped dialog buttons; blank Library galleries; "AI _PIPELINE NOTES" (an `&` swallowed as a shortcut marker); undersized hit areas; stray focus ring; 1 400 px reading lines at 2560; leaked exception text as the main player message; a half-empty text table.

## Not verified / residual risk

* Accessibility with a real screen reader; keyboard walk-through was designed (tab order, names) and asserted for names, not exercised end to end by a person.
* The new banner states "greenscreen likely → key it out?" has no automated test (the suggestion needs a real green template; the logic is a direct reading of the stored suggestion and the configured threshold).
* No owner usability session.
