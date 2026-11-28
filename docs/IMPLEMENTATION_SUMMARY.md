# UI redesign — implementation summary

Scope: the whole desktop UI (`pyro_factory/ui/`). No change to the database schema, the backend packages, the render pipeline or any file under `library/`, `runtime/`, `results/`. The app stayed runnable after every step.

## Before / after

| | Before | After |
|---|---|---|
| Review, nothing to do | ![](screenshots/before_review.png) | ![](screenshots/after_review_empty.png) |
| Review, with videos | — (every video was labelled in the dev database; shown with the *All* tab) | ![](screenshots/after_review_all.png) |
| Research | ![](screenshots/before_research.png) | ![](screenshots/after_research.png) |
| Compose | ![](screenshots/before_composition.png) | ![](screenshots/after_composition_loaded.png) |
| Library | ![](screenshots/before_library.png) | ![](screenshots/after_library.png) |
| Empty database, every page | — | `after_empty_review.png`, `after_empty_research.png`, `after_empty_composition.png`, `after_empty_library.png` |
| Laptop size 1280×720 | clipped / overlapping | `after_review_1280x720.png`, `after_compose_1280x720.png` |

Screenshots were rendered offscreen under WSL (fonts fall back to DejaVu Sans, wider than Segoe UI; the "offline" player message is the test environment, not the app).

## What was built

### New files
* `ui/components.py` — `button` (variants), `card`, `heading`, `divider`, `PageHeader`, `EmptyState`, `Disclosure`, `Toast`.
* `ui/icons.py` — 15 SVG-path line icons, tinted at run time.
* `ui/assets/` — `chevron-down/up/right.svg`, `check.svg` (Qt styles need files for arrows and the check mark).

### Rewritten
* `ui/theme.py` — tokens (colour, type, spacing, radius) and a complete stylesheet built from them: buttons with four variants and all states, inputs with visible arrows, tables, lists, scroll bars, menus, tooltips, toast, nav.
* `ui/library_view.py` — Templates / Backgrounds / Music tabs with counts, details panel with picture, empty state.

### Reworked
* `ui/window.py` — shell: navigation rail (icons + labels, collapses to icons on narrow windows, choice remembered), page header with title and purpose, per-page status-line hints, `Ctrl+1…4`, to-review badge, toast + status-line feedback (`notify`), search progress in the status line. Review page: header actions (progress, reload, *Find new memes*), tabs + search on one row, list controls above the list, empty states in place of the blank workspace, detail pane that wraps instead of widening, *AI & pipeline notes* collapsed. Compose entry logic (`_enter_composition`): picked in Research → open one → latest.
* `ui/composition.py` — chooser at page level; empty state (no meme / no template); side panel reordered to Text → Meme → Greenscreen → Background → Length → Clips → Sound; rows split so nothing overflows; horizontal scroll removed; render card compact (list and buttons appear only when there is a render); one primary button; `Discard` as danger; smaller minimum canvas and frame strip; `latest()` and `reload_libraries()`.
* `ui/research.py` — columns rebalanced for laptop width, empty state, `Add to library` / `No match found` labels, tokens instead of hex colours, smaller thumbnails and preview.
* `ui/player.py` — message placeholder wraps properly and no longer paints its background over its buttons.
* `ui/widgets.py` — `FlowLayout` invalidates itself on add / remove, chips elide, shorter OCR checkbox label.
* `ui/dialogs.py`, `ui/prepare.py` — titles use the shared styles.
* `README.md` — window description, layout, labels.

### Tests
* `tests/test_ui.py` — 8 new tests: empty states and their actions, narrow-window navigation and remembered choice, page titles and hints, toast + status line, navigation badge, stylesheet resolves, icons render and buttons get variants.
* `tests/test_studio.py` — one expectation updated (`ADD TO LIBRARY` → `Add to library`) and one rewritten (the "no template" case now asserts the empty state instead of the canvas text).

## Significant decisions

1. **Left navigation rail instead of top tabs.** The four pages are not equals: three are a pipeline, one is a store. A rail can express that, scales to more pages, and gives room for a count badge. Cost: 200 px of width → the rail collapses to icons below 1500 px.
2. **Empty states replace empty screens, everywhere.** The most common "bug report" an owner would make is "it's blank". Each empty state names the reason and offers the one next step.
3. **Compose opens something.** A pipeline page that opens empty is a dead end; the page now resumes work. This is the one behavioural change beyond layout: navigation to Compose no longer resets the open meme to the Research selection unless Research's selection changed.
4. **Order controls by use, not by implementation.** Text first; sequence and sound last.
5. **No new architecture.** All components are thin Qt widgets over the existing stylesheet; every public attribute the tests and the pages used is preserved; no business logic moved.
6. **Dark only.** See `DESIGN_SYSTEM.md`.

## Remaining limitations (honest list)

* **Compose's side panel is still a long scroll** (seven cards). The order is better, but a real step-by-step flow or collapsible sections would be the next improvement; they were not done because the cards' visibility is driven by state (keyed, clip selected, …) in 2 300 lines of page logic, and wrapping them risked regressions.
* **Dialogs** (prepare, add clip, new meme, duplicate) inherit the new look but were not redesigned as guided steps.
* **No light theme, no high-contrast theme, no accessible names** on the custom-painted widgets (list delegate, timelines, canvas).
* **Real video playback and the Windows rendering** (Segoe UI, DPI scaling) were not exercised — everything ran offscreen under WSL.
* Some painter colours in the canvas widgets are still literals.
