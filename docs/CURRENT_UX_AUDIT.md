# UX audit of the previous interface

Audit of the window as it was before this redesign, from rendering every page (`docs/screenshots/before_*.png`) and reading the code. Problems are ranked: **P1** blocks or misleads the user, **P2** costs time or trust every day, **P3** polish. "Status" says what happened to each one (see `IMPLEMENTATION_SUMMARY.md`).

## P1 — blocks or misleads

### 1. A finished Review screen looked broken
* **What:** when everything worth reviewing is labelled (the owner's real state: 45 / 45 labelled) the page showed an empty list, a black player saying "Nothing selected", an empty detail pane, four label buttons that did nothing, and every tab showing "0". The only hint was one grey sentence in the middle of the left column.
* **Why it matters:** it looks like a crash; the user does not learn that this is success, nor what to do next.
* **Impact:** the page the user lands on first reads as an error.
* **Replace with:** one message ("All caught up"), the one next action ("Find new memes") and a way out ("Show all videos").
* **Files:** `ui/window.py` (`ReviewWindow.refilter`, `_empty_text`).
* **Status:** fixed (`EmptyState`).

### 2. Compose was a dead end
* **What:** opening Compose without having just picked a meme in Research showed a black canvas with one line of text, and a side panel of nine cards, all greyed out. A meme whose template was missing looked the same. Navigating Compose → Library → Compose silently **reloaded the Research selection and dropped the meme you were editing**.
* **Why / impact:** the user cannot tell what is wrong or how to continue, and can lose their place.
* **Replace with:** open the meme being edited, else the most recently edited one; if there is none, say so and offer *Go to Research* / *+ New meme*; if the meme has no template, say that and offer *Find the template*.
* **Files:** `ui/window.py` (`goto`), `ui/composition.py` (`set_meme`, `_rebuild`).
* **Status:** fixed.

### 3. Compose side panel overflowed and hid its most-used controls
* **What:** at 450 px the side panel needed more width than it had: a horizontal scrollbar appeared and the Greenscreen card, spin boxes and buttons were cut off. The pinned Render card took ~220 px of height for an empty list and disabled buttons. The most-edited control — the German **text** — was the 7th of 8 scrolling cards, below the greenscreen, meme, length and background cards. At 1280×720 the preview canvas drew over its own hint and play bar.
* **Impact:** the main task (change the text, render) needed scrolling and hunting; controls were physically unreachable.
* **Replace with:** the order the work happens in (text → meme placement → greenscreen → background → length → clips → sound), rows that fit, a compact Render card, a canvas that can shrink.
* **Files:** `ui/composition.py` (`_side`, `_stage`), `ui/composition_widgets.py`.
* **Status:** fixed; the panel is still long (see "Remaining").

### 4. The detail pane could widen beyond the window
* **What:** an AI-guess chip of up to 70 characters, an error chip, and a 70-character checkbox label set the pane's minimum width above what the window gave it: a horizontal scrollbar and clipped text at 1280 px.
* **Replace with:** chips elided to a line with the full text in a tooltip; the creator / stats row wraps; shorter label.
* **Files:** `ui/widgets.py` (`chip`, `Timeline`), `ui/window.py` (`DetailPane`).
* **Status:** fixed.

## P2 — costs time every day

### 5. Controls without visible affordances
Combo boxes had no drop-down arrow and spin boxes had clipped, arrow-less buttons (the stylesheet removed the native ones without replacing them). **Files:** `ui/theme.py`. **Status:** fixed (SVG arrows).

### 6. Context-free chrome
The status bar showed the *Review* shortcuts and the "45 / 45 labelled" progress on every page, including Library. No page said what it was for. **Replace with:** page title + one-line purpose; hints that change with the page; progress and *Find new memes* only on Review. **Status:** fixed.

### 7. Seven primary-looking buttons
`#act` (a bold, thick-bordered button) was used for *Find new memes*, *Search*, *Add to library*, *Open composition*, *Add video / image*, *Follow it* and *Render video*. Several appeared in one view, so none stood out. Labels shouted (`ADD TO LIBRARY`, `THIS MEME USES GREENSCREEN`). **Replace with:** one primary per area, a `danger` look for *Discard*, sentence case. **Status:** fixed (button variants).

### 8. The Review filter row did not fit
Search, seven tabs, three drop-downs, the primary button and a refresh button on one row; tab widths were estimated from font metrics, so tabs were clipped ("Not meme", "AI-rejected") whenever the real font differed. **Replace with:** tabs + search on one row; list controls (status, sort, minimum score) above the list they control; tab width from the real size hint. **Status:** fixed.

### 9. Library: two giant empty galleries and a text-only detail
Backgrounds and music were stacked, each with a 170 px minimum and empty space; the template's details were one grey text block at the bottom with no picture; no empty state. **Replace with:** Templates / Backgrounds / Music tabs with counts, a details panel with the template's picture and actions, an empty state that points to Research. **Status:** fixed.

### 10. Research was dense and fragile at laptop width
Three columns with fixed-width players; at 1280 px the result cards, the "No matching source found" button and the query chips were cut off; no empty state; error text and stale `RuntimeError` text clipped inside the player placeholder. **Status:** fixed (balanced columns, shorter labels, empty state, wrapped player message).

## P3 — polish

| # | Finding | Status |
|---|---|---|
| 11 | Dozens of hard-coded hex colours and inline `setStyleSheet` strings across the pages | tokens in `theme.py`; the most visible ones migrated, a few canvas/painter colours remain |
| 12 | "AI & pipeline notes" always expanded although rarely needed | collapsed by default (`Disclosure`) |
| 13 | Dialog titles styled inline (20 px bold, ALL-CAPS) | use the shared title styles, sentence case |
| 14 | A mouse click on a nav button left a focus ring on a different page's button | nav buttons take no focus; Ctrl+1…4 switch pages |
| 15 | Page was called *Composition* in the nav and *Compose* in the text | one name: *Compose* |
| 16 | No feedback that a background search finished unless the user looked at the status bar | floating toast + status line |

## What was already good (kept)

Keyboard-first labelling (M / N / F / U, J / K), the explainable score breakdown, undo/redo everywhere in Compose, the live preview that is the render code, "nothing is deleted" as a rule, stage-before-commit for the library, and the honest wording around AI estimates.
