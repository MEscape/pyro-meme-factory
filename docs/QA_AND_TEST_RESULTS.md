# QA and test results (2026-11-22)

## Environment

WSL2, Python 3.14 venv, PySide6 6.12, `QT_QPA_PLATFORM=offscreen`, Qt WebEngine / Multimedia libraries extracted to a temp folder. **Not tested:** Windows, Segoe UI, DPI scaling, real video playback, a real TikTok / YouTube session. Offscreen screenshots use DejaVu Sans (wider than Segoe UI), so text-fitting results are conservative.

## Automated tests

| Run | Result |
|---|---|
| `tests.test_ui tests.test_studio tests.test_library tests.test_tracking` (after the main redesign) | 152 tests, **OK** (606 s) |
| `tests.test_ui tests.test_studio` (after the last edits: nav focus, status-line job label, font weight, Research widths) | 75 tests, **OK** (686 s) |
| Backend suites (`test_ai`, `test_analyzer`, `test_db`, …) | not re-run: no backend file was touched |

A first run after the redesign had one failure, `test_no_template_shows_a_clear_message`, which asserted the old canvas text. The behaviour intentionally changed (empty state with *Find the template*), so the test was rewritten to assert it. 8 tests were added (see `IMPLEMENTATION_SUMMARY.md`); `ADD TO LIBRARY` → `Add to library` was updated in one assertion.

## Rendered-interface checks

Every page was rendered from a **copy** of the real database (45 labelled videos, 6 projects, 3 templates, 1 background) and from an **empty** database, then inspected. Defects found this way and fixed:

| Found by looking at the render | Fix |
|---|---|
| Combo / spin arrows missing, spin buttons clipped | SVG arrows in the stylesheet |
| Sliders drawn as thick double bars | invalid QSS selector order (`:disabled::sub-page`) corrected |
| Empty-state text cut off | fixed width for the wrapped label |
| Verdict tabs clipped ("Not meme", "AI-rejected") | width from the real size hint |
| Filter row did not fit at 1280 px | list controls moved above the list |
| Table header drawn white | transparent header and corner |
| Compose side panel overflowed horizontally; greenscreen card cut off | rows split, scroll bar removed, min width 470 |
| Compose: preview canvas drew over its hint and play bar at 1280×720 | smaller minimum canvas and frame strip |
| Detail pane wider than its column at 1280 px (long chip, long checkbox, stats column) | chips elide, stats wrap, shorter label |
| Player placeholder text clipped and its background painted over the buttons | full-width label, object-named background |
| Research cards and buttons cut off at 1280 px | columns rebalanced, shorter labels, smaller thumbnails |
| A stray focus ring on the Review nav button while Library was open | nav buttons take no focus |
| Running search hidden when the rail is collapsed | job text moved to the status line |

Note on method: screenshots must flush deferred deletes (`sendPostedEvents(DeferredDelete)`); without that, widgets removed by `clear_layout` linger at their default 640×480 size and look like layout bugs. This cost one false alarm.

## Workflow and state coverage

| Area | Checked | How |
|---|---|---|
| Review — nothing to do, no videos, no match for filters | yes | empty database / real database / test |
| Review — with videos, labelling, tab counts, empty-state actions | yes | tests + render (*All* tab) |
| Research — list, empty list, no template | yes | render, tests |
| Compose — open meme, no meme, meme without template, Compose → Library → Compose | yes | render, `test_studio` |
| Library — templates, empty, tabs with counts | yes | render |
| Navigation — `Ctrl+1…4`, page titles and hints, badge, rail collapse / expand and remembered choice | yes | tests |
| Feedback — toast + status line | yes | test |
| Window sizes 1180×680 minimum, 1280×720, 1400×860, 1920×1080 | 1280×720, 1400×860, 1920×1080 rendered; the minimum size was not rendered | screenshots |
| Long / missing data (long chips, long titles, no thumbnail, no file) | long chips and titles, no thumbnail: yes | render |
| Keyboard: labelling keys, J / K, search `/`, F5, Ctrl+Z / Y | exercised by existing tests; not re-tested by hand | tests |
| Light theme | not applicable (dark only) | — |

## Not verified

* A real discovery run, real video playback, rendering a video through the new Compose page (the render path is unchanged and covered by `test_render`, which was not re-run).
* The look on Windows with Segoe UI at 125–150 % scaling.
* Screen-reader behaviour.
