# Information architecture

## Principle

Organise by what the owner is trying to do, in the order they do it — not by how the code is split. The work is a pipeline with one resource store, so the navigation is too.

```
Pyro Factory
├── WORKFLOW
│   ├── 1  Review     judge what the engine found           (label videos; every label teaches the ranking)
│   ├── 2  Research   find the original template            (search, compare, add to library)
│   └── 3  Compose    build your German version             (text, greenscreen, background, clips, sound → render)
└── RESOURCES
    └── Library       what you keep                         (Templates · Backgrounds · Music)
```

Global actions are not buried in a menu: *Find new memes* and the labelling progress live in the Review header (the only page where they mean something); a running search shows in the status line on every page, so the user never loses track of background work.

## Where things live (and why)

| Level | Contents | Reasoning |
|---|---|---|
| **Navigation rail** (always visible) | the four pages, a to-review count on Review, collapse toggle | answers "where am I / where can I go"; the count answers "is there work waiting?" |
| **Page header** (always visible) | page title, one sentence of purpose; Review adds progress, reload and the primary action | answers "what can I do here" without documentation |
| **Page body** | the working area of that page | one purpose per page |
| **Status line** | keyboard hints for *this* page; short feedback messages; the state of a running search | secondary, never blocks |
| **Toast** | the result of something that finished in the background (search done, search failed) | feedback without a modal dialog |
| **Dialogs** | only decisions that need an answer before continuing: duplicate found, prepare (trim / background removal), new meme, add clip, confirm done / discard | everything else is inline and undoable |

## Review

```
Header      Review · purpose · [labelled n / N ▮▮▮▯] [⟳] [Find new memes]
Tabs        Likely · Meme · Maybe · Not meme · AI-rejected · Other · All        [search]
List        status ▾  sort ▾  score ≥        │  Player │ Details │
            ranked videos                    │         │ verdict, what the video says, the joke,
                                             │         │ why this score, text over time, AI notes (collapsed)
Action bar  Meme M · Not meme N · Footage F · Unsure U · note · ◀ ▶
```

* **Progressive disclosure:** *Likely* is the default tab; AI-rejected and low-score videos are one click away, never deleted. *AI & pipeline notes* are collapsed.
* **Empty states:** "No videos yet" → *Find new memes*; "All caught up" → *Find new memes* / *Show all videos*; "Nothing matches" → *Clear filters*.
* **Smart default:** after a label, the next unlabelled video opens; when nothing is left the app looks for new memes by itself (existing behaviour, unchanged).

## Research

Left: the memes worth researching (status chips: searching / source / ready …). Centre: the Pyro meme next to its original template, its text, the AI's (labelled) guess. Right: *Find the original* — query, suggestions, preview, ranked results, and the three outcomes *Add to library* · *More candidates* · *No match found*. Own memes (made without a Pyro original) are listed first.

Empty state: "No memes to research yet" → *Go to Review* / *+ New meme*.

## Compose

```
Chooser      Meme ▾ · + New meme · Mark as done · Discard           (always visible)
Left         9:16 preview, what the mouse moves, undo / redo, play bar, frame strip
Right        in order of use:  Text → Meme placement → Greenscreen → Background → Meme length → Clips → Sound
Pinned       Render (quality, Render video, progress, finished renders)
```

* **Opening Compose:** the meme just picked in Research; else the one already open; else the most recently edited one. Backgrounds and music added in Library are visible immediately.
* **Empty states:** no meme at all → *Go to Research* / *+ New meme*; a meme without a template → *Find the template* (opens Research on that meme).
* **One primary action in view:** *Render video*.

## Library

Tabs with counts: **Templates** (table + a details panel with picture, file, usage, *Open source page*, *Show file*), **Backgrounds**, **Music**. Empty Templates → *Go to Research*.

## Navigation behaviour

* `Ctrl+1…4` switch pages; leaving a page stops its media; entering refreshes from the database.
* The rail collapses to icons below 1500 px window width (or by choice with the toggle; the choice is remembered) so the pages keep their room on a laptop.
* Moving between pages never discards work: Compose keeps its meme, Review keeps its selection and filters.

## Naming

One name per thing: **Compose** (not "Composition"), **Library**, **Template** (the original video), **Meme** (a discovered or own project). Buttons are sentence case; destructive and irreversible-looking actions always say what is kept ("Nothing is deleted").
