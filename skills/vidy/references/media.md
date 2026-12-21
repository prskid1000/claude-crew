# Evidence media (`pokey.py evidence`, `vidy`)
Sections: L7-17 Flow · L19-25 Fetchers · L27-43 Detect · L45-60 Pictures and index · L62-69 Analysis doc ·
  L71-87 Verify loop and bench · L89-97 Resources and config

Read by: vidy, any agent given a video or screenshot link (pokey "Evidence"), kitty (detector fixes).

## Flow
- A tester's evidence link (video, screen recording, screenshot) -> a time-indexed text index (~100 tokens per 30 s chunk)
  + frames on demand; no agent watches a bug video whole.
- `pokey.py evidence index <link>` (fetch + index, prints it) -> `keyframes (unread: run vidy)`: `vidy` (ROUTER.md R19)
  reads them, writes the screen text back -> later agents read the index -> `pokey.py evidence read-chunk <key> <start>
  <end> | -At <m:ss> -Window <s> | -AroundError [-Frames 3] [-Size 1280] [-Item <task>]` (that window's events, speech,
  screen text, unread keyframe paths + JPEG frames for Read).
- Also `fetch <link>`, `frames <key> [-Segment <n>]`, `write-vision <key> -File <items>`, `feedback <key> -File <verify>`,
  `bench [-Key <k>] [-Record]`, `status`.
- Files: `kitlib/pokey/video.py` (the whole flow; `pokey.py evidence <verb>` passes through), `kitlib/crafty/lib/video.py`
  (pass-through + the `local-stt` lease), `kitlib/pokey/lib/media_grab.py` (headless stream / image grab: Playwright + Chrome).

## Fetchers
One pipeline for every video; per source a thin fetcher (link -> local file + sidecars), tried in `media.fetchers` order:
- `file` · `jam-public` (`<jam>.md`, `<jam>/transcript.md`, stream URL from a throw-away headless browser, yt-dlp)
- `sharepoint` (yt-dlp + a cookies file per host; none or expired -> `unreadable: re-auth needed`, never a login)
- `gdrive` (Drive / Meet recordings via `gws`) · `jira` (attachment URL, the tracker adapter's `JIRA_*` env)
- `image` (image host page: the image element, headless) · `ytdlp` (Loom, YouTube, Vimeo, ...) · `http` (direct media URL)
- `manual` (`unreadable: <reason>, ask the tester for the file`)

## Detect
Cached per video (`<runtime>/cache/media/<key>/`, key = sha of the link); re-index on a new file, pipeline version, or a
change of `detect` / `chunk` / `stt` settings or `vidy.segmentSec`. Pixels only (cv2 + numpy + ffmpeg), BGR frames at
`detect.fps`, long edge `detect.edge` (`edgeHi` from 1440p up):
- Per-video noise model: 16 px block counts of the max-channel difference, block means, codec pulses.
- Masks: pointer (learned template), caret, ticker (small region stepping at a steady beat, e.g. a recorder's timer: never
  an event), animation.
- Episodes against a reference frame: settle 0.3 s, transient peak, a state held >= 0.2 s inside a long episode, scroll by
  row / column profiles, fade / dim.
- Selection: lazy greedy coverage under budget `frames` + `framesPerMin` (<= `maxFrames`), then every distinct state shown
  whole by one frame while the budget lasts. Coverage fill (over budget, events `coverage-fill`): a held screen or still
  0.5 s sample no kept frame shows to `fillCoverage` of its content (pointer, animation, mid-change, blends aside) gets a
  frame; so does a stretch of `fillSec` shown less.
- Events: `page-change`, `modal` / `modal-closed`, `scroll`, `toast` (corner panel gone within 10 s, also over a page change),
  `highlight` (a dark-theme row tint is no toast), `text`, `change`, `transient`, `animated` (loading / playback: ONE event
  per region with its duration, <= 3 frames), `idle`, `cursor`, `click?` (guessed from the pointer); each with `before` /
  `after` / `peak` keyframes, `(same)` for a revisit.

## Pictures and index
- Each keyframe's cheapest picture showing all of it: a full frame (native, long edge <= 2000 px, `keyframes/kNNN-*.jpg`),
  or a delta = its base keyframe + native crops of the differing blocks (merged while the union costs no more,
  `deltaMarginPx`, Claude's 28 px patch grid) when <= `deltaShare` of a full frame. Deltas on one base within `montageSec`
  share one montage (`keyframes/mNNN-*.png`, tiles labelled `kNNN m:ss @x,y`, <= 1568 px and 1568 patches: never shrunk).
  Token cost (`claude_tokens`): one per 28 x 28 patch after Claude's resize.
- Sidecar actions: `<media>.events.json` beside a local file (pokey `lib/browser.py` `record()`, phoney `events`) anchors
  keyframes: each action's settled after-frame kept, line `click "Save" [pokey] k003->k004`; times = `at` - `start`.
- Transcribe: sidecar transcript / VTT first, else the local OpenAI-compatible STT server on speech pieces; silent tracks
  skipped.
- Vision (no model call): keyframes per `vidy.segmentSec` segment, listed per chunk as `keyframes (unread: run vidy)`; vidy
  reads ONLY these, in batches of `vidy.batch`. `write-vision` merges screen text + one UI line per frame into
  `vision.json` (WARN for a non-keyframe), logs frames, image tokens, spend (kitlog `media-vision`), rebuilds the index;
  segment vidys' writes merge; `-Refresh` keeps vidy's reading.
- Build: `index.md`, `chunk.minSec`-`maxSec` chunks split at page changes / modals / idle, error flags; over
  `twoLevelOverSec` a section index + `index-sNN.md`.

## Analysis doc
- `video_doc.py`; `evidence doc <key> -File <json> [-Item <task>] [-Mr <url>]`; kind `video-analysis`, any video.
- JSON (`answer`, `findings` required; the rest empty = left out): `answer` · `title` · `context` {`kind` `product`
  `environment` `location` `recorded` `item`} · `timeline` [{`t` `ref` `action` `screen` `outcome`}] · `failures` [{`t`
  `ref` `what` `box` (fractions) `errors` [{`source` `text`}]}] · `findings` · `mismatches` [{`task` `video`}] · `steps` ·
  `questions` · `confidence` `why`.
- Published per `media.vidy.docTarget`, linked per `.attach`; the index's `analysis doc:` line: later agents read it, never
  the video.

## Verify loop and bench
- By script (zero tokens; kitlog `media-verify` / `media-tune`): after vidy's answer, `verify <key> -Tune` in the background.
- `label` (oracle: every frame up to 30 fps at full resolution; a state = a screen held >= 0.3 s; ticker and pointer
  changes make no state; tiny or low-contrast changes ambiguous) -> the detector's keyframes -> `feedback`: `labels.json`
  beside the media, one `<state>/media/feedback.jsonl` row per miss, the clip in `<state>/media/corpus.json`. Perfect ->
  `passed`.
- A miss -> `tune`: coordinate descent over thresholds, block counts, settle time, coverage levels against the synthetic
  gate + corpus; at corpus recall 1.0 with every gate it applies (`<state>/media/params.json`, a log line, a learn signal),
  else names the clips and windows a kitty (kind fix) must fix in code.
- vidy only confirms ambiguous misses (cap `vidy.labelTokens`), never edits the detector. Media, labels, corpus, feedback,
  params stay local (git-ignored); the kit holds only the generator code (a test checks it).
- `bench`: 11 synthetic clips with exact ground truth + 6 crf-36 variants (generated into the cache). Gate: recall and key
  recall 1.0, precision >= 0.85, the 30 s loading = one event with <= 3 frames, no dark-theme toast, a ticking timer no
  event, a toast over a page change one event, no frame twice. Plus every corpus clip with cached media: fails on a drop
  below its recorded recall, a rise over its recorded image tokens, labels' `expect` rows `{kind, t0, t1, [box], [minSec],
  [absent]}`; `-Record` stores both, never worse. The corpus keeps media of the newest `corpus.keep` clips (`corpus.pin`:
  never evicted); older ones `media: evicted` (`index <link>` fetches again). Measured speed and accuracy: `note find media`.

## Resources and config
- One OS lock per video key (a second agent waits, then reads the same cache). STT holds lease `local-stt` (one job, bound
  to its process); the memory gate reserves `stt.ramGB` (kind `local-ai`); server silent or a wait past `-WaitMinutes` ->
  "waiting for local AI", index without speech. The kit never starts or reconfigures the STT server.
- Config: `media` in kit.local.json, every key optional (`fetchers`, `<fetcher>.hosts`, `detect`, `corpus`, `chunk`,
  `stt`, `vidy`); keys and defaults: `DEFAULTS` in `kitlib/pokey/video.py`. `sharepoint.cookies` (`{host | "*": <cookies.txt
  path>}`): local only. `detect.deltaShare` 0 = full frames only. `vidy.model` = the agent's model; `vidy.docTarget`
  report | file; `vidy.attach` item | none. Env `KIT_MEDIA_CONFIG`: a JSON file with a media object on top (tests).
- Needs: yt-dlp, ffmpeg + ffprobe, Python OpenCV + numpy, Playwright and Chrome / Edge for headless grabs; optional `gws`.
