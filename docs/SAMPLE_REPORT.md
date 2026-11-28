# Sample report — REAL results, NOT test data

Produced on 2026-11-21 with `python main.py discover --creator pyros_fourlife`, `--creator mrpyromanager`, then `analyze --stale` / `analyze` after the fixes listed below. Everything in the tables is from real public TikTok videos run through the real pipeline (real download, real OCR, real JEV router calls). **No label here comes from a human domain expert**; the verdicts are the engine's own (`auto_verdict`). Synthetic data exists only inside `tests/`.

* Videos known: 45 — meme 22, maybe 9, not_meme 5, rejected_by_ai 8, failed 1, not analysed 0.
* AI cost of the latest analysis of each video: **$0.0475** for 44 videos (JEV router, triage + analysis). Earlier passes cost ≈ $0.04 more (not recorded: re-analysis overwrites the row). Avg 47.0 probe frames, 18.1 OCR calls per video; 587 timed text observations stored.
* Only two creators were analysed: these numbers describe those two accounts, not the German Pyro scene.

## Top results (meme / maybe)

| score | verdict | creator | on-screen text (AI-corrected) | formats | video |
|---|---|---|---|---|---|
| 90 | meme | @pyros_fourlife | Sobald meine Eltern meine Einkaufsliste sehen | text_situation, cutout_over_footage | [7682423053799787808](https://www.tiktok.com/@pyros_fourlife/video/7682423053799787808) |
| 90 | meme | @pyros_fourlife | Wie ich nach der Einkaufstour mein feuerwerk filme: | text_situation, cutout_over_footage | [7698763386670026016](https://www.tiktok.com/@pyros_fourlife/video/7698763386670026016) |
| 90 | meme | @pyros_fourlife | Wie ich meine Einkaufsliste zusammen rechne | text_situation, cutout_over_footage | [7675400312848469281](https://www.tiktok.com/@pyros_fourlife/video/7675400312848469281) |
| 90 | meme | @pyros_fourlife | IN 138 TAGEN IST SILVESTER / Pov: Warten bis Silvester ist / Entwurf:  | pov, text_countdown | [7674320299449453857](https://www.tiktok.com/@pyros_fourlife/video/7674320299449453857) |
| 89 | meme | @pyros_fourlife | Ich nach der Einkaufstour nachdem ich nicht alles bekommen habe | text_situation, cutout_over_footage | [7679727839893130528](https://www.tiktok.com/@pyros_fourlife/video/7679727839893130528) |
| 88 | meme | @pyros_fourlife | Wie ich am 29.12 allen auf dem Parkplatz mein Kofferraum zeige | text_situation, cutout_over_footage | [7703993096446430497](https://www.tiktok.com/@pyros_fourlife/video/7703993096446430497) |
| 88 | meme | @pyros_fourlife | Nach weihnachten kommt Silvester / MOHOHOHON / HONONONON / OHOHONONO / | text_situation, cutout_over_footage | [7703227935901207840](https://www.tiktok.com/@pyros_fourlife/video/7703227935901207840) |
| 88 | meme | @pyros_fourlife | MEINE ELTERN SOBALD SIE MEIN FEUERWERK SEHEN | text_situation, cutout_over_footage | [7675010999736487201](https://www.tiktok.com/@pyros_fourlife/video/7675010999736487201) |
| 87 | meme | @pyros_fourlife | „Es gab Probleme bei deiner Bestellung“ | screenshot_meme, cutout_over_footage | [7697278316927126817](https://www.tiktok.com/@pyros_fourlife/video/7697278316927126817) |
| 87 | meme | @pyros_fourlife | Wenn die Nachbarn am 1.1 fragen wer die halbe Straße weggesprengt hat | text_situation, cutout_over_footage | [7701705014829649184](https://www.tiktok.com/@pyros_fourlife/video/7701705014829649184) |
| 86 | meme | @pyros_fourlife | In 71 Tagen ist Silvester | text_countdown, cutout_over_footage | [7699093780728646944](https://www.tiktok.com/@pyros_fourlife/video/7699093780728646944) |
| 86 | meme | @pyros_fourlife | In 134 Tagen ist Silvester | text_countdown, cutout_over_footage | [7675736237042437408](https://www.tiktok.com/@pyros_fourlife/video/7675736237042437408) |
| 85 | meme | @pyros_fourlife | Pyros am 29.12 auf dem weg zu lidl | cutout_over_footage, text_situation | [7703603893636320545](https://www.tiktok.com/@pyros_fourlife/video/7703603893636320545) |
| 85 | meme | @pyros_fourlife | 🤷: Hast du die Einkaufstour schon durchgeplant? | cutout_over_footage, text_situation | [7688733671930514720](https://www.tiktok.com/@pyros_fourlife/video/7688733671930514720) |
| 85 | meme | @pyros_fourlife | In 46 Tagen ist Silvester | text_countdown, cutout_over_footage | [7708467402714926368](https://www.tiktok.com/@pyros_fourlife/video/7708467402714926368) |
| 85 | meme | @pyros_fourlife | In 57 Tagen ist Silvester | text_countdown, cutout_over_footage | [7704370731018112288](https://www.tiktok.com/@pyros_fourlife/video/7704370731018112288) |
| 84 | meme | @pyros_fourlife | IN 63 TAGEN IST SILVESTER | text_countdown, cutout_over_footage | [7702094676836371745](https://www.tiktok.com/@pyros_fourlife/video/7702094676836371745) |
| 84 | meme | @pyros_fourlife | IN 54 TAGEN IST SILVESTER | text_countdown, cutout_over_footage | [7705461839307607328](https://www.tiktok.com/@pyros_fourlife/video/7705461839307607328) |
| 83 | meme | @pyros_fourlife | Wie Pyros am 29.12 mit vollem Einkaufswagen ausm Lidl gehen | cutout_over_footage, text_situation | [7702536256407735585](https://www.tiktok.com/@pyros_fourlife/video/7702536256407735585) |
| 83 | meme | @pyros_fourlife | In 69 Tagen ist Silvester | text_countdown, cutout_over_footage | [7699856102774623520](https://www.tiktok.com/@pyros_fourlife/video/7699856102774623520) |
| 83 | meme | @pyros_fourlife | 🤷: Sie haben das Feuerwerk wieder aufgefüllt | cutout_over_footage, text_situation | [7674626043889716513](https://www.tiktok.com/@pyros_fourlife/video/7674626043889716513) |
| 82 | meme | @pyros_fourlife | :Kauf doch mal das Öko Feuerwerk / :Kauf doch mal das VORTE Öko Feuerw | reaction_clip, cutout_over_footage | [7702892198081072416](https://www.tiktok.com/@pyros_fourlife/video/7702892198081072416) |
| 78 | maybe | @pyros_fourlife | 38 TAGEN IST SILVESTER / Einkaufsliste zu rechne | cutout_over_footage, reaction_clip | [7674741998263225632](https://www.tiktok.com/@pyros_fourlife/video/7674741998263225632) |
| 75 | maybe | @mrpyromanager | Wer erinnert sich | image_slideshow, reaction_clip | [7682061441519717665](https://www.tiktok.com/@mrpyromanager/video/7682061441519717665) |
| 75 | maybe | @mrpyromanager | Wenn du deine Nachbarn nicht magst: | text_situation, reaction_clip | [7658808098508885280](https://www.tiktok.com/@mrpyromanager/video/7658808098508885280) |
| 75 | maybe | @pyros_fourlife | In 66 Tagen ist Einkaufstour | text_situation, reaction_clip | [7700284514806910240](https://www.tiktok.com/@pyros_fourlife/video/7700284514806910240) |
| 69 | maybe | @pyros_fourlife | Ich haballes 0-13-40 / bei Lidl bekommen / ,lch hab alles bei Lidl bek | cutout_over_footage | [7698419436096654625](https://www.tiktok.com/@pyros_fourlife/video/7698419436096654625) |
| 68 | maybe | @pyros_fourlife | In 64 Tagen sehen die Tische wieder so aus 🤩 | text_countdown, text_situation | [7701059796069322016](https://www.tiktok.com/@pyros_fourlife/video/7701059796069322016) |
| 68 | maybe | @mrpyromanager | reden! / + 680K SUBS / + 428M VIEWS / + 2100+ VIDEOS | cutout_over_footage, reaction_clip | [7681456450278919457](https://www.tiktok.com/@mrpyromanager/video/7681456450278919457) |
| 67 | maybe | @pyros_fourlife | Pyros nach Silvester. | cutout_over_footage, text_situation | [7700211513457478944](https://www.tiktok.com/@pyros_fourlife/video/7700211513457478944) |
| 64 | maybe | @mrpyromanager | Diese Zeiten... | split_screen, reaction_clip | [7667180406935915808](https://www.tiktok.com/@mrpyromanager/video/7667180406935915808) |

## Analysed but ranked low (`not_meme`)

| score | verdict | creator | on-screen text | formats | video |
|---|---|---|---|---|---|
| 45 | not_meme | @mrpyromanager | ah sogar noch so dieses mäßig alte Design / ne / aber ich irgendwie so | reaction_clip, picture_in_picture | [7681416633797053728](https://www.tiktok.com/@mrpyromanager/video/7681416633797053728) |
| 45 | not_meme | @mrpyromanager | HBL / The Godfather 3 / en 3 | picture_in_picture, reaction_clip | [7679540958165241121](https://www.tiktok.com/@mrpyromanager/video/7679540958165241121) |
| 45 | not_meme | @mrpyromanager | „ICH KANN DA NICHT MAL REINGUCKEN“ 😳 | text_situation, mixed_overlays | [7670233364745522465](https://www.tiktok.com/@mrpyromanager/video/7670233364745522465) |
| 31 | not_meme | @mrpyromanager | Neues Video online! / Youtube: MrPyroManager | static_image_text, text_only_video | [7659435491271511328](https://www.tiktok.com/@mrpyromanager/video/7659435491271511328) |
| 15 | not_meme | @mrpyromanager | ANAULEUTE / DIE HEUTE ROTLERN / FALSFSUCH / NIKNSEpIZ / NOCHNIEMANDGES |  | [7679825520720170272](https://www.tiktok.com/@mrpyromanager/video/7679825520720170272) |

## Discarded by AI triage (rows kept, reason stored)

| score | creator | AI reason | video |
|---|---|---|---|
| 20 | @pyros_fourlife | footage 0.95: English on-screen text, not a German meme setup line; just fireworks packaging footage. | [7698022879719361825](https://www.tiktok.com/@pyros_fourlife/video/7698022879719361825) |
| 20 | @mrpyromanager | footage 0.90: Simple product clip of Knallbomben, no meme setup text or punchline character. | [7683226900604521760](https://www.tiktok.com/@mrpyromanager/video/7683226900604521760) |
| 15 | @pyros_fourlife | unrelated 0.95: Twitch/EAFC stream clip, no fireworks packaging or pyro scene content | [7682823538264395040](https://www.tiktok.com/@pyros_fourlife/video/7682823538264395040) |
| 15 | @mrpyromanager | other 0.90: German text but no fireworks, packaging, or pyro scene context; just a bag on pavement. | [7702932211670011168](https://www.tiktok.com/@mrpyromanager/video/7702932211670011168) |
| 6 | @mrpyromanager | other 0.95: Gaming clip (Fireworks Mania) with German text, not a Pyro scene meme. | [7700090501009116448](https://www.tiktok.com/@mrpyromanager/video/7700090501009116448) |
| 4 | @mrpyromanager | promo 0.90: Self-promo for a new TikTok account, not a meme setup/punchline format. | [7653644137811430689](https://www.tiktok.com/@mrpyromanager/video/7653644137811430689) |
| 2 | @mrpyromanager | footage 0.90: Shows firework product and launch footage, no German meme setup text or punchline. | [7695282472686259489](https://www.tiktok.com/@mrpyromanager/video/7695282472686259489) |
| 1 | @mrpyromanager | unrelated 0.95: German text but no fireworks, packaging, or pyro scene elements. | [7678813988393651488](https://www.tiktok.com/@mrpyromanager/video/7678813988393651488) |

## Failed

* `tt_7686615928884268321`: acquire: download produced no video file

## What I checked by hand (honest accuracy notes)
* **Two false rejections found and fixed.** The first real run discarded two genuine memes by the reference creator: a cat in a wizard hat over a wall of firework packaging ("Es gab Probleme bei deiner Bestellung", the AI called the wall "DVD/game shelves") and a dancing-Elmo countdown ("IN 54 TAGEN IST SILVESTER", "just a countdown"). Fixes: prompt now describes packaging walls, cut-out characters and the countdown series; 4 frames at 640 px; a **safety net** (a triage "no" cannot discard a video whose metadata still signals `#Meme/#MemeCut`; it goes on to OCR + full analysis). Afterwards both are `meme`. I only know about these because I had watched those videos earlier; **other false rejections among unwatched videos cannot be excluded.**
* **Recall gap found and fixed:** videos from monitored creators without fireworks words in the caption were never queued (e.g. "Wer erinnert sich", whose firework photos only the AI can see). They are queued now; "Wer erinnert sich" is `potential` (75).
* Rejections I verified: "Pyro season officially started" overlay is English, so it is correctly out under the German-only rule. A German skit by a pyro creator without any fireworks ("Wenn die Frau euch beim Abendessen wieder zutextet") is rejected as not a Pyro meme; that follows your rule, but tell me if such videos should stay.
* Model flakiness seen in real answers, now handled and tested: `overlay_text` as one string, `is_meme: 0` next to a correct joke explanation, an empty answer when the model spent its whole budget on hidden reasoning (the fallback model then answered).
* Failures are real acquisition problems (HTTP 403, a post without a video file); failed videos are retried automatically up to 3 times.
* Borderline reaction/product clips can get triage `yes` but a capped final score (`not_meme`): label them in `results/latest.json`; that feedback is what `calibrate` needs.
* OCR still drops spaces and sometimes merges a product label into a caption line; `on_screen_text_ai` is the readable text, raw OCR keeps the timestamps.
* No precision/recall is claimed: there are 0 human labels yet.

