# Design system

Single source: `pyro_factory/ui/theme.py` (tokens + the Qt stylesheet), `pyro_factory/ui/components.py` (shared widgets), `pyro_factory/ui/icons.py` (icons), `pyro_factory/ui/assets/` (SVG arrows and tick for the stylesheet).

Direction: a quiet, dark, desktop-native look — restrained colour, one accent, hierarchy from type weight and spacing rather than borders and boxes. Dark only: the app was always dark and the media it edits (video, canvases) reads best on dark; a light theme is not implemented.

## Tokens

### Colour

| Token | Value | Use |
|---|---|---|
| `BG` | `#0e1014` | window |
| `SIDEBAR` | `#0b0d11` | navigation rail, status bar |
| `PANEL` | `#14171c` | cards |
| `CARD` | `#1a1e25` | inputs, buttons, list rows |
| `HOVER` / `SELECT` | `#21262f` / `#283042` | hover / selected |
| `BORDER` / `BORDER_STRONG` | `#262b34` / `#343b48` | hairlines / hover and focus-adjacent borders |
| `TEXT` / `MUTED` / `FAINT` | `#e8eaf0` / `#9099a8` / `#656d7b` | primary / secondary / disabled and tertiary |
| `ACCENT` (+ `ACCENT_HOVER`, `ON_ACCENT`) | `#5b8def` | the one action colour; text on it is `#0b1020` |
| `SUCCESS` `WARNING` `DANGER` `VIOLET` | `#3ec56f` `#e6b422` `#e5484d` `#a78bfa` | status only: meme / maybe / failed / AI-rejected |
| `VIDEO_BG` | `#08090c` | behind video and canvases |

Colour carries meaning, never decoration: green = meme, amber = maybe / warning, red = not meme / failed / discard, violet = AI-rejected, blue = the action you can take or the thing selected. Verdict and label colours are exported as `VERDICT` / `LABEL`.

### Type, spacing, shape

| Token | Values |
|---|---|
| `FONT_FAMILY` | Segoe UI Variable → Segoe UI → Inter → Noto Sans → sans-serif |
| `FONT` | small 11 · body 13 · title 15 · heading 22 (px) |
| Weights | 400 body, 500 nav, 600 labels / buttons / titles, 700 page title |
| `SPACE` | 4 · 8 · 12 · 16 · 24 |
| `RADIUS` | control 8 · card 12 · pill 10 |
| Elevation | none on surfaces (flat); the toast has a 1 px stronger border |

### Interaction states

Every interactive control defines: **hover** (lighter surface and stronger border), **pressed**, **focus** (accent border), **checked / selected** (`SELECT` surface), **disabled** (`FAINT` text, `PANEL` surface). Primary buttons additionally brighten on hover. Tooltips are styled once (`QToolTip`).

## Components

| Component | API | Notes |
|---|---|---|
| Button | `components.button(text, variant, tip, icon)`; or set `variant` property | variants: `primary` (filled accent; the next step, one per area), `default`, `ghost` (no border: toolbars, refresh), `danger` (red text, red hover). `objectName "act"` is kept as an alias of primary for older code |
| Segmented control | `QPushButton#seg` with `pos` first / mid / last | Review verdict tabs, Library tabs |
| Navigation | `QPushButton#nav` (icon + label; icon-only when `compact`) | checked = current page |
| Card | `components.card()` | the only boxed surface; used for groups that need a boundary |
| Section label | `components.heading(text)` | small uppercase muted label |
| Page header | `PageHeader(title, subtitle)` with an `actions` layout | title 22 px, one-line purpose |
| Empty state | `EmptyState(icon, title, text, primary, secondary)` with `primary` / `secondary` signals and `.set()` | icon + title + one explanation + at most two actions |
| Disclosure | `Disclosure(title, body, expanded=False)` | a section closed until its title is clicked |
| Toast | `Toast(parent).show_message(text, kind, ms)` | kinds info / ok / warn / error; fades out; non-blocking |
| Chip / pill | `widgets.chip`, `widgets.pill` | chips elide to one line (full text in the tooltip) |
| Icons | `icons.icon(name, colour, active)` / `icons.pixmap` | 15 line icons from SVG paths, tinted at run time, HiDPI aware |
| Flow layout | `widgets.FlowLayout` | wraps chips and link rows instead of widening the pane (now invalidates itself when items change) |
| List row | `widgets.VideoDelegate` | score badge, headline, creator and stats, label tag |
| Inputs | line edit, combo box, spin box, check box, slider, progress bar | all restyled in the stylesheet; combo and spin arrows and the check mark are SVG files because Qt draws none once the native ones are styled away |

## Rules for new UI

1. Take colours, sizes and radii from `theme`; do not write hex values or pixel sizes into a page.
2. Make buttons with `components.button` (or set `variant`); never more than one `primary` in a view.
3. Never leave a screen blank: if it can be empty, give it an `EmptyState` that says why and what to do.
4. Anything longer than one line that is not essential goes behind a `Disclosure`; anything that can be long (chips, titles) elides or wraps and keeps the full text in a tooltip.
5. Icon-only buttons need a tooltip. Labels are sentence case.
6. Long work runs on a job (`QRunnable`) and reports through signals; the page shows progress and a way to cancel.

## Known gaps

* Some painter colours in the canvas widgets (`composition_widgets.py`: timeline bars, clip-strip colours, the pink snapping guide) are still literals; they are drawn with `QPainter`, not the stylesheet.
* No light theme, no high-contrast theme, no user-adjustable scale (the app follows the OS / Qt scale factor).
* Accessible names / descriptions are not set on custom-painted widgets (list delegate, timelines, canvas).
