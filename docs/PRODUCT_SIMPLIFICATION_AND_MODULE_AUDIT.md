# Product simplification and module audit

Rule followed: simplify what the user sees, never what the data needs. Nothing in `library/`, `runtime/`, `results/` or the schema changed; no backend service was removed.

## Navigation destinations

| Destination | Value | Separate? | Decision |
|---|---|---|---|
| **Review** | The entry point: find, judge and teach the ranking | Yes | Keep. Gains *Research this meme →* for videos called a meme, so the pipeline continues from here |
| **Research** | Find the original template for a meme; add it to the library | Yes — different job, different data (search results, decisions) | Keep. Dead buttons removed; a banner states the step |
| **Compose** | Build and render the German version | Yes — the main creative workspace | Keep. Rare controls folded; banner replaces the render pop-up |
| **Library** | Browse what is kept (templates, backgrounds, music) | **Questionable** — see below | Keep as a page, simplify |

### Is the Library a separate module?

Backgrounds and music can be added and chosen inside Compose (the *Background* card and the *Sound* section each embed the same gallery), and templates are added through Research. So the Library page *duplicates* upload and selection, and is the only place to **inspect** templates (file, source link, usage) and to see everything that is stored.

Options considered: (a) remove the page and put its three lists into Compose and Research; (b) keep it. Chosen: **(b)** because (a) would remove the only overview of stored files and the only place to open a template's source page or its folder, and would need new UI in two other places. Mitigation: the page is last in the rail, separated from the workflow, named by what it is, and its empty states point back to the workflow. It is the first candidate to fold into a menu if the owner finds they never open it.

## Controls and features

| Item | Where | Decision |
|---|---|---|
| Reload button (⟳) | Review header | **Removed from view**; the page reloads on entry and on `F5` (still documented in the status line) |
| *Mark as done* | Compose chooser | **Shown only once a render exists** (and appears in the post-render banner); it meant nothing before |
| *Discard* | Compose / Research | Kept; shown as a danger button |
| *Add to library*, *More candidates*, *No match found*, *Open composition* | Research | **Shown only when applicable** (candidate marked correct / results exist / template exists) |
| Clip sequence, *Add video / image*, black fades | Compose | **Folded**; opens itself when the meme has more than one clip |
| Meme length (trim) | Compose | **Folded** |
| Sound (meme / background / music volume + switches) | Compose | **Folded** |
| *When the text is shown* (timeline, from/to, whole time, span clip) | Compose | **Folded** |
| *Position, movement and following* (original movement, object following) | Compose | **Folded** |
| Selected-clip card | Compose | Already shown only for a non-meme clip |
| Background card | Compose | Already shown only for a keyed meme (greenscreen / cut-out) |
| Scope and status filters in Research (*To research / Everything*, *Active / …*) | Research | Kept: they are independent dimensions (scope and status) and tests and behaviour depend on both. Labels shortened |
| *Score ≥*, *Sort*, status filter | Review | Kept, moved above the list they control; tabs and search stay in the page row |
| Raw-OCR checkbox, AI & pipeline notes | Review | Kept (explainability is a product principle); notes folded |

## Duplicated or overlapping features

| Overlap | Resolution |
|---|---|
| Research list vs Review list (both list memes) | Not merged: Review shows *candidates to judge*, Research shows *memes you decided to pursue* with a different status model. The *Research this meme →* action links them. |
| Background / music galleries in Compose and in Library | Same component (`AssetGallery`), same empty state; Library gives the overview, Compose the quick pick (see above). |
| Discard in Research and Compose | Same backend call; each appears where the user is deciding. |
| "Found N new videos" toast and status text | One `notify()`: toast plus status line for keyboard users. |

## What was deliberately not removed

* The *Footage* and *Unsure* labels (they feed the learning and exports).
* The *Likely / Meme / Maybe / Not meme / AI-rejected / Other / All* tabs (the safety net for overruling the AI; *Likely* is the default).
* Own-meme creation (a distinct entry: *+ New meme* in Research and Compose).
* The CLI: unchanged, and the UI never duplicates it beyond *Find new memes* (which shares its lock).

## Next candidates (not done)

* Fold the Library into a menu if usage shows it is rarely opened.
* Replace *+ New meme* in two places by one entry in the chooser.
* Move *Discard* into a "…" menu once the toolbar has more than three actions.
