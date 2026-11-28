# Research report — the German Pyro meme scene (2026-11-21)

**Read this first.** This is a small, honest sample, not a survey of the scene. What was and was not possible:

| Source | Access | Result |
|---|---|---|
| TikTok profile page `@pyros_fourlife` | public HTML works | profile data + (via yt-dlp) the 40 newest video captions/stats |
| TikTok videos (public URLs) | yt-dlp download works | 14 videos downloaded temporarily, sampled into 8 frames + OCR, **frames looked at**, videos deleted |
| TikTok hashtag pages / search | **blocked** (yt-dlp: "No working app info"; web search does not index TikTok) | no hashtag-based creator discovery was possible |
| YouTube search | works (metadata only) | titles/channels/view counts of ~65 results for 3 German queries |
| YouTube video download | failed ("Requested format is not available", no JS runtime) | no YouTube video was watched, titles only |
| Know Your Meme / web search | works | all "pyro meme" hits are Team Fortress 2 / YouTuber content → strong exclusion rule |

Consequences: only **two** TikTok creators were examined in depth, so claims about "the scene" are claims about these two accounts
and YouTube titles. No numbers about the scene (market share of a format, posting rates) are given because none were measured.
Everything below marked *(inferred)* is my reading, not something a source stated.

## 1. Reference creator: `@pyros_fourlife`

* Bio (public): "🎆 Aus liebe zum Feuerwerk · 📍 Germany · Insta: Pyros_FourLife · YouTube: PyrosFourLifeYT". Language `de`.
  1,128 followers, 115 videos, 15.8k likes at research time. Also posts unrelated Twitch/EA FC clips.
* The 40 newest videos: 30 carry `#Meme` (28 of them also `#MemeCut`), all with `#pyro #silvester #feuerwerk`; 6 more only `#CapCut`/`#2026`, **captions are only emoji**.
  Videos are mostly 6–15 s (range 6–27 s). Views range 120 – 14,600 (median 734): small account, typical "small video with a recognisable joke".
* **The joke is never in the caption.** It is in an on-screen overlay. This is the single most important finding: caption/hashtag
  classification cannot find this creator's memes; OCR of the video is mandatory. Also: hashtags `#pyro #silvester #feuerwerk`
  appear on ordinary footage too, so they prove nothing about meme-ness; `#MemeCut` is the only discriminating tag, and still
  needs confirmation from the video.
* **Dominant format ("MemeCut", *inferred* from CapCut template naming + what is visible):** a person/character is cut out of its
  background and composited over fireworks footage (shop shelves, a car boot full of cartons, a shopping cart, a wall of
  firework packaging). One static German caption line sets up the situation. The cut-out acts out the punchline (dance, rage, serious
  stare, laughter). 6–15 s, one scene, usually no hard cuts.
* Typical caption openers: *Sobald …*, *Wie ich …*, *POV: …*, *Nach weihnachten kommt …*, quote lines „Ich hab alles bei Lidl bekommen",
  countdown *IN 63 TAGEN IST SILVESTER* (63 and 54 seen → daily series).
* Recurring situations: the **Einkaufsliste / Einkaufstour**, **Lidl** (also Aldi, Norma, Tedi) shelves, **parents** reacting,
  **29 December** shopping rush, filming the haul, Silvester anticipation, the **price/quality** of "Öko Feuerwerk".

## 2. Other accounts (distinguishing memes from footage)

| Account | Platform | Evidence | Verdict (confidence) |
|---|---|---|---|
| `@mrpyromanager` (MrPyroManager) | TikTok + YouTube | 15 newest videos: skits and duets (*"Wenn die Frau euch beim Abendessen wieder zutextet"*, *"Wer erinnert sich"* nostalgia slideshow) mixed with product clips (*Knallbomben bei Tedi*), police/F1 livestream clips, an HBL-battery test | **Personality, mixed.** Some real memes, some footage. Needs per-video analysis; one of his best-viewed memes (19.9k) has **no fireworks in it at all** (selfie + caption). (medium) |
| `PyroMemes` | YouTube | channel name; titles "PYRO MEMES 2019 #1", "2022 #4" (200–284 s compilations) | Likely a meme compilation channel. **Not watched.** (low) |
| `MEsc` | YouTube | "Deutschen Memes zum wegwerfen II Silvester Feuerwerk Memes"; also Lidl haul videos | Mixed meme compilations + haul footage. Not watched. (low) |
| `MrPyroManager Memes`, `hendparty` | YouTube | 3–23 s clips tagged `#MEME`, "Ab zu Lidl" | Re-posts of the TikTok person. Not watched. (low) |
| `Hayk` | YouTube | "KUGELBOMBE KAI UWE Silvester 2021 2022" 1.98 M views, 67 s | Possibly viral clip with a quoted name; **cannot tell** from the title. (very low) |
| `PyroStop`, `Fondors Feuerwerks Welt`, `Knallwerk`, `StreetFireworker`, `FireworksandBalloons`, `Pyro Guys` … | YouTube | haul / unboxing / test / reaction / fails videos, 150–9,600 s | **General fireworks creators**, not meme creators. Useful as the negative class. (medium: titles) |
| `DerBalkonultra` ("Pyrotechnik ist doch kein Verbrechen") | TikTok (press) | German press: behind "Pyrotechnik" as Jugendwort 2024 | A **different scene** (football-ultras use of Pyrotechnik). Relevant as a source of false positives for the word *Pyrotechnik*, not as a fireworks-community creator. (medium, from press snippets only) |
| TikTok `hekination`, `pyromemes`, `pyromanager`, `pyrostop` | TikTok | `#HEKINATION` appears on two @pyros_fourlife videos; handles checked for existence only | `hekination` 14 followers 0 videos, `pyromemes` 0 videos (name taken, empty), `pyrostop` 6 videos: **nothing usable**. |

## 3. Taxonomy findings (see `pyro_factory/data/taxonomy.json`)

Validated from real videos (status `observed`): content categories *shopping_spending, parents_family, pyro_insider*; formats
*cutout_over_footage, reaction_clip, movie_tv_reference, pov, image_slideshow, screenshot_meme, text_countdown, text_situation*;
humor *relatable_situation, reaction, exaggeration, insider_reference, unexpected_punchline, parody*.

**New labels not in the brief:** `silvester_anticipation`, `community_nostalgia`, `personality_skit`, `supermarket_chaos`,
`picture_in_picture`, `text_countdown`, `cutout_over_footage` (the "MemeCut" format).

**Brief suggestions never seen** (kept as `suggested`, unverified): neighbors/public reactions, expectation-vs-reality, pyro addiction
humor, product jokes (as a meme, not a showcase), split screen, before/after, text-only video, wordplay, sarcasm, irony, comparison.
Nothing here says they do not exist; the sample is too small.

## 4. Real examples (what the code was developed against)

Full records, including visible text, visual description and confidence, are in `pyro_factory/data/examples.json` and the table `research_examples`.
Labels there are the assistant's, from looking at frames, **not** a domain expert's. Your own `label` commands override them.

| # | Creator | URL | On-screen text | What happens | Label |
|---|---|---|---|---|---|
| 1 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7682423053799787808 | "Sobald meine Eltern meine Einkaufsliste sehen" | serious-faced man reading a booklet in front of a firework-packaging wall, face close-up | meme |
| 2 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7698419436096654625 | „Ich hab alles bei Lidl bekommen" | loaded car boot; cut-out man in suit thrashes and screams in a cardboard box | meme |
| 3 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7703227935901207840 | "Nach weihnachten kommt Silvester" | Grinch in Santa jacket dances on a cart full of fireworks | meme |
| 4 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7702094676836371745 | "IN 63 TAGEN IST SILVESTER" | man in blue suit dances in a fireworks aisle (prices on shelf = scene text) | meme |
| 5 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7698763386670026016 | "Wie ich nach der Einkaufstour mein feuerwerk filme:" | small cut-out figure films, shocked face, over a packaging wall | meme |
| 6 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7702892198081072416 | "…: Kauf doch mal das Öko Feuerwerk" | streamer-style man laughs, hand over mouth | meme |
| 7 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7670125939350588704 | "POV: Lidl am 29.12" | macaques swarm bananas inset over a fireworks shelf | meme |
| 8 | @pyros_fourlife | https://www.tiktok.com/@pyros_fourlife/video/7674741998263225632 | profile-page UI + "Kaffee oder Tee?" | screenshot of own profile, grey laughing baby cut-out | unsure (little fireworks) |
| 9 | @mrpyromanager | https://www.tiktok.com/@mrpyromanager/video/7678813988393651488 | "Wenn die Frau euch beim Abendessen wieder zutextet" | shirtless man rolls eyes; no fireworks | unsure (German humor, not Pyro) |
| 10 | @mrpyromanager | https://www.tiktok.com/@mrpyromanager/video/7682061441519717665 | "Wer erinnert sich" | slideshow of old pyro-shopping photos | meme (picture-only fireworks) |
| 11–14 | OCR only, not looked at | see `pyro_factory/data/examples.json` (…7705461839307607328, …7697278316927126817, …7683226900604521760, …7702932211670011168) | | | lower confidence |

## 5. German Pyro vocabulary

*Observed* in real captions/titles/overlays: **Einkaufsliste, Einkaufstour, Lidl / Aldi / Norma / Tedi / Penny, Batterie, Kugelbombe,
Knallbomben, F1** (Kategorie F1), **Silvester, Eltern, Nachbarn, Pyro Zone, Öko Feuerwerk, Sortiment**, manufacturers/products
**WECO (Daredevil, Flashbang), Nico (Jokers Inferno), Lesli, HBL**, product names seen in scene text (Goldenspider, Vortex, Kingpin, Tornado, Cimy Titan).
*Background knowledge, not verified in this research* (low trust, `confidence: background`): Verbund, Klasek, Funke, Jorge, Comet, Broekhoff.
*Hypotheses* (search experiments only): "feuerwerker humor", "nur pyros verstehen das", "wenn der pyro", "pyro starterpack", "erwartung vs realität".

## 6. Actual memes vs ordinary footage (what separates them in this sample)

1. A **joke overlay** (setup sentence) that is not a title: *Sobald / Wie ich / Wenn / POV / quote*.
2. **Something that acts out the punchline** (cut-out character, reaction clip, inset clip) in addition to the footage.
3. **Short** (6–15 s), a single idea, no commentary. Footage/haul/test videos are long (35 s – 1 h), have titles instead of setups,
   and mention product names, prices, counts of "Schuss/Effekte".
4. Scene text (packaging, price tags, shelf labels) is present in memes too, so **text ≠ joke**; position/size/colour of the text matter.

## 7. Open questions for the project owner

* Is a German meme **by a pyro creator but not about fireworks** (examples 8, 9) wanted? Currently ranked low (fireworks relevance gate).
* Are daily **countdown** posts memes or content? Currently scored as weak memes.
* Please tell me / label which of the 14 above you disagree with; that is the fastest way to improve the rules.

## Sources
* TikTok: https://www.tiktok.com/@pyros_fourlife , https://www.tiktok.com/@mrpyromanager (public profile pages and videos, accessed 2026-11-21)
* YouTube search results (yt-dlp `ytsearch`), queries "Pyro Meme Silvester", "Feuerwerk Meme Lidl Silvester", "Pyro Humor Eltern Einkaufsliste Feuerwerk"
* Know Your Meme (TF2 "pyro" results): https://knowyourmeme.com/memes/the-pyro , https://knowyourmeme.com/memes/flash-warning-tiktok-transitions
* Press on "Pyrotechnik" Jugendwort 2024: https://www.giga.de/artikel/pyrotechnik-bedeutung-des-jugendwortes-auf-tiktok/ , https://quillbot.com/de/blog/jugendsprache/pyrotechnik/
* Sonntagsblatt "silvester memes": https://sonntagsblatt.de/artikel/silvester-memes ; OMR on German fireworks YouTube marketing: https://omr.com/de/daily/feuerwerks-marketing-youtube/
