# Design system refinement (phase 2)

Builds on `DESIGN_SYSTEM.md`. Only what changed or was decided is listed.

## Visual identity

A tool for **pyrotechnics memes** at night: a near-black, slightly cool neutral stage, and one **ember** accent. The only ornament is a small firework-burst mark beside the name. Everything else is typography, spacing and surface contrast.

| Token | Before | Now | Why |
|---|---|---|---|
| `ACCENT` | `#5b8def` blue | `#ff7a45` ember | Generic blue-on-dark read as a template; ember is the theme of the product and stays distinct from the verdict colours (green / amber / red / violet) |
| `INFO` (new) | — | `#5b8def` | Blue is kept for *information* only (a linked source chip, a format tag, an info banner) so it never competes with the action colour |
| `ON_ACCENT` | `#0b1020` | `#14080a` | Text on the ember button |
| `FAINT` | `#656d7b` | `#7b8494` | 3.7:1 → 5.1:1 on the window |
| `INPUT_BORDER` (new) | `BORDER` | `#586174` | Field and check-box outline 1.7:1 → 3.1:1 (WCAG 1.4.11) |
| `LABEL["footage"]` | orange `#f08c3a` | teal `#35b8c6` | Orange now belongs to the accent |
| Card border | 1 px `BORDER` | none | Groups are separated by surface (`PANEL` on `BG`) and spacing; fewer lines, calmer page |

Measured contrast (WCAG formula, on `BG #0e1014` / `PANEL #14171c` / `CARD #1a1e25`): text 15.8 / 14.9 / 13.9 · muted 6.6 / 6.3 / 5.8 · faint 5.1 / 4.8 / 4.4 · ember 7.4 / 6.9 / 6.5 · green 8.5 / 8.1 / 7.5 · red `#e5484d` 4.9 / 4.6 / 4.3 (used for labels with text; large or bold) · text on ember 7.3. Not every pair reaches 4.5:1: *faint on CARD* is 4.4 and *red on CARD* is 4.3; both are used only for disabled or bold short labels.

## Typography

Unchanged scale (11 / 13 / 15 / 22). Page title weight 700; the brand 17 px / 700 with slight letter-spacing; small uppercase section labels keep 11 px / 600 / 1 px tracking. Disclosure headers use the same small-caps style so folded sections read as part of the same system.

## Navigation

Rail item: icon (muted → ember when current) + label; the current page has a `SELECT` surface and a 3 px ember bar on its left edge; hover lightens; Tab focus shows a 1 px white ring; compact mode (icon-only) keeps the accessible name and a tooltip. The brand mark and name sit above; the collapse toggle at the bottom.

## New and changed components

| Component | Purpose | Notes |
|---|---|---|
| `NextStep` | The one line that states where the work stands and offers up to two actions | kinds: info (blue bar), ok (green), warn (amber), busy (ember); icon + sentence + `[secondary] [primary]`; hidden when there is nothing to say. Used by Compose and Research |
| `fit_dialog(dialog)` | A dialog is never smaller than its content | sets `SetMinimumSize` on the dialog layout; applied to every dialog |
| `Disclosure` | Folded section | title escapes `&`; header hit area ≥ 24 px; used for Compose's rare controls and Review's AI notes |
| `EmptyState` | Reason + one action | now also used inside `AssetGallery` (Backgrounds / Music) |
| Chip button (`#chipbtn`) | Suggested queries | replaced an inline style; elides long text, tooltip holds the full text |
| Button hit areas | `link`, `disclose`, `chipbtn` | `min-height 16 + padding 4` = 24 px (measured) |

## Component consistency checks

* **Heights:** every visible push button, combo box and field is ≥ 24 px high at 1280×720 on all four pages (measured by script; the inner line edits of spin boxes report 20 px but sit inside 30 px controls).
* **Dialogs:** title in `pagetitle`, a muted one-line explanation, content, a button row `[secondary …] ─ [Cancel (ghost)] [Primary]`. Applied to *New meme*, *Add a video or image*, *Prepare*, *Duplicate*.
* **Button emphasis:** one `primary` per area. After this round: Review → *Find new memes*; Research → *Open composition* / banner actions; Compose → *Render video* (plus the banner's primary when it is the blocking step); dialogs → their one primary.
* **State styling:** hover, pressed, focus (white 1 px ring), checked, disabled defined once for buttons; fields share border / hover / focus rules.
* **Duplicates removed:** a local `_card` / `_heading` in Compose now delegate to `components`; a second copy of the status colours in the Research page now reads `theme`.

## Rules added

1. If a thing cannot apply, do not show it; say why in a `NextStep`.
2. A modal dialog is for a decision, not for news.
3. Every icon-only control gets a tooltip **and** an accessible name; every field with only a placeholder gets one too (enforced by `test_nothing_without_text_is_unnamed_for_a_screen_reader`).
4. A page must fit the minimum window (`test_every_page_fits_the_smallest_supported_window`).
5. Interactive targets are at least 24 px in both directions.

## Still open

* Painter colours in `composition_widgets.py` (timeline bars, clip-strip colours, the pink snap guide) are literals.
* No light or high-contrast theme.
* Focus ring is the same white 1 px border for every control; WCAG 2.4.13 (AAA) asks for a thicker indicator.
