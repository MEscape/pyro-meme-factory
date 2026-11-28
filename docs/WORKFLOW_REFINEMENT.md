# Workflow refinement

The state model below is read from the backend (`projects.review_status`, `sources.download_status`, `memes.auto_verdict` / `user_label`, the render job), not invented for the UI.

## State model

| Entity | States (from the code) | Where it shows |
|---|---|---|
| Video | `meme` · `maybe` · `not_meme` · `rejected_by_ai` · `failed` · `not_analysed`; label `meme` / `not_meme` / `footage` / `unsure` / none | Review tabs, list tag, detail header |
| Meme project | `new` → `researching` → `source_selected` → `ready` → `done`; side exits `no_source`, `discarded` | Research list chip; Compose chooser; banners |
| Template source | download `done` · `link_only` · `failed` · `interrupted` · `downloading` | Research (retry), Library (status column), Compose (empty state when no file) |
| Discovery job | running / stopping / finished / failed | Review button (*Find new memes* ↔ *Stop searching*), status line, toast |
| Render job | idle · running (frame n / N, current element) · cancelled · failed · finished | Render card; banner (*Rendering…* → *Rendered…*) |
| Keying | greenscreen yes / no / undecided; cut-out stored or not; background chosen or not | Greenscreen card; banner |

## Workflow 1 — Judge what was found (Review)

* **Objective:** label the videos worth keeping; the system learns from it.
* **Inputs:** none (the list is the input). **Automatic:** score, reasons, AI text, joke, stream. **Optional:** a note.
* **Before:** label → next video; no connection to what happens to a meme.
* **Now:** *M / N / F / U* + auto-advance unchanged (the fast path stays fast). When the current video is labelled *Meme*, **Research this meme →** appears in the action bar and opens Research on it. Nothing to review → "All caught up" with *Find new memes* / *Show all videos*. Header shows progress and the one primary action.
* **Decision:** no wizard — one-key labelling is the point.

## Workflow 2 — Find the original (Research)

* **Objective:** get the template video into the library, cut to the part you need.
* **Inputs:** a meme (given). **Automatic:** AI queries, thumbnail look-alike ranking, duplicate check. **Required from the user:** mark the matching result *Correct*. **Optional:** trim, background removal.
* **States and what is offered:**

| State | Banner | Buttons shown |
|---|---|---|
| No results yet / searching | — (progress strip) | Search |
| Results, none marked | "Click a result to preview it, then mark the clip that matches as ✓ Correct." | Search, More candidates, No match found |
| One marked Correct | "Add “…” to your library? You can trim it before it is saved." **[Add to library]** | + Add to library |
| Template in library | "This meme has its original template in your library." **[Open in Compose]** | Open composition (centre), Search |
| No match confirmed | (status chip *no source*) | Search again |

* **Kept as a dialog, not a wizard:** *Prepare* (trim + background removal) — one screen, one purpose, two optional controls; four or more steps would justify a wizard, this has one.

## Workflow 3 — Make the video (Compose)

* **Objective:** German text on the template, rendered.
* **Required:** a template (else the empty state: *Find the template*). **Required only if keyed:** a background. **Optional:** everything else. **Automatic:** text and position from the Pyro video, auto-fit of the meme, greenscreen suggestion, start in the latest meme.
* **Entry:** the meme just picked in Research → else the one already open → else the latest edited. Moving between pages never discards the open meme.
* **What the banner says, in priority order:**

| Condition | Banner |
|---|---|
| Rendering | "Rendering… frame n / N · Now: …" **[Cancel render]** |
| Just rendered, not edited since | "Rendered … Your meme is ready." **[Open video] [Mark as done]** |
| Greenscreen undecided and the template is ≥ the configured green fraction | "This template looks like a greenscreen (87 % …). Key the green out?" **[Yes, key it out] [No]** |
| Greenscreen on, no background | "The green needs a background to be replaced by…" **[Choose a background]** |
| otherwise | no banner |

* **Layout by use:** Text (open) → Meme placement → Greenscreen → Background (only when keyed) → folded: *Meme length*, *Clips*, *Sound*; Render pinned at the bottom. The first screen contains what is needed to finish the typical meme.
* **Decision:** guided by state, not by steps. Rationale: Compose is revisited repeatedly by one expert, its parts are independent and undoable (Ctrl+Z, 100 steps), and a wizard would hide the live preview's direct manipulation. The research (see `UI_UX_RESEARCH_AND_DESIGN_PRINCIPLES.md`) supports wizards for long, linear, unfamiliar tasks; this is none of those.

## Workflow 4 — Own meme

*+ New meme* (Research and Compose) → name + pick a library template (primary **Use this template**) or **Search for another template…**; Cancel is ghost. Unchanged flow, fixed dialog (never clips, primary last, no ALL-CAPS heading).

## Workflow 5 — Recovery

| Failure | What the user sees | Way out |
|---|---|---|
| Video cannot be loaded (Review / Research) | "This video could not be loaded." + the reason in small type | *Try again*, *Open on TikTok* |
| Template file missing / download failed (Research) | message in the template player + chip | *Retry download* |
| No template for a meme (Compose) | empty state "This meme has no template yet" | **Find the template** (opens Research on it) |
| Search failed (Review) | red toast "Search failed: …" | *Find new memes* again |
| Render failed / cancelled | text under the Render card; banner disappears | edit and render again |
| Duplicate found when adding to library | duplicate dialog with both entries | use existing / add anyway / add another section |
| No AI key | the AI features are skipped and the rules-based path runs (see the README: "No API key → everything still runs") | add the key to `.env` |
