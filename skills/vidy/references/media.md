# Evidence media (`pokey.py evidence`, `vidy`)
- What: tester evidence links (videos, screen recordings, screenshots) -> a time-indexed text index (~100 tokens per 30 s
  chunk) + frames on demand; no agent watches a bug video whole. `pokey.py evidence index <link>` (fetch + index, prints
  it) -> unread keyframes: `vidy` (ROUTER.md R19) reads them, writes the screen text back -> later agents read the index
  -> `pokey.py evidence read-chunk <key> <start> <end> | -At <m:ss> -Window <s> | -AroundError [-Frames 3] [-Size 1280]
  [-Item <task>]` (that window's events, speech, screen text, unread keyframe paths + JPEG frames for Read). Also `fetch
  <link>`, `frames <key> [-Segment <n>]`, `write-vision <key> -File <items>`, `feedback <key> -File <verify>`, `bench [-Key
  <k>] [-Record]`, `status`.
- Files: `kitlib/pokey/video.py` (the whole flow; `pokey.py evidence <verb>` passes through), `kitlib/crafty/lib/video.py`
  (pass-through + the `local-stt` lease; supervise imports it to see the lease), `kitlib/pokey/lib/media_grab.py`
  (headless stream / image grab: Playwright + Chrome).
- One pipeline for every video; per source a thin fetcher (link -> local file + sidecars), tried in `media.fetchers` order:
  `file` · `jam-public` (`<jam>.md`, `<jam>/transcript.md`, stream URL from a throw-away headless browser, yt-dlp) ·
  `sharepoint` (yt-dlp + a cookies file per host; none or expired -> `unreadable: re-auth needed`, never a login) ·
  `gdrive` (Drive / Meet recordings via `gws`) · `jira` (attachment URL, tracker adapter's `JIRA_*` env) · `image` (image
  host page: the image element, headless) · `ytdlp` (Loom, YouTube, Vimeo, ...) · `http` (direct media URL) · `manual`
  (`unreadable: <reason>, ask the tester for the file`).
- Index stages, cached per video (`<runtime>/cache/media/<key>/`, key = sha of the link); re-index on a new file, pipeline
  version, or a change of `detect` / `chunk` / `stt` settings or `vidy.segmentSec`:
  - detect (pixels only, cv2 + numpy + ffmpeg): BGR frames at 10 fps, long edge 960 (1280 from 1440p up).
    - Per-video noise model: 16 px block counts of the max-channel difference, block means, codec pulses.
    - Masks: pointer (learned template, one pointer), caret, ticker (small region stepping at a steady beat, e.g. a
      recorder's timer: never an event), animation.
    - Episodes against a reference frame: settle 0.3 s, transient peak, a state held >= 0.2 s inside a long episode,
      scroll by row / column profiles, fade / dim.
    - Selection: lazy greedy coverage under budget `frames` + `framesPerMin` per minute (<= `maxFrames`), then every
      distinct state shown whole by one frame while the budget lasts. Coverage fill (over budget, events
      `coverage-fill`): a held screen or still 0.5 s sample no kept frame shows to `fillCoverage` (0.99 of its content,
      pointer and animation aside; mid-change, mid-scroll, mid-fade, blends excluded) gets a frame; so does a stretch of
      `fillSec` shown less.
    - Events: `page-change`, `modal` / `modal-closed`, `scroll`, `toast` (corner panel gone within 10 s, also over a page
      change under it), `highlight` (a fill: a dark-theme row tint is no toast), `text`, `change`, `transient`, `animated`
      (loading / playback: ONE event per screen region with its duration, <= 3 frames), `idle`, `cursor` moves, `click?`
      (guess from the pointer); each with `before` / `after` / `peak` keyframes, `(same)` for a revisit.
    - Pictures: each keyframe's cheapest one showing all of it: a full frame (native, long edge <= 2000 px,
      `keyframes/kNNN-*.jpg`), or a delta = full keyframe (its base) + native crops of the differing blocks in place
      (merged while the union costs no more, `deltaMarginPx`, Claude's 28 px patch grid) when <= `deltaShare` of a full
      frame. Deltas on one base within `montageSec` share one montage (`keyframes/mNNN-*.png`, tiles labelled `kNNN m:ss
      @x,y`, <= 1568 px and 1568 patches: never shrunk); no crop = same screen as its base, no image. Coverage and recall
      count a delta by base + crops. Token cost (`claude_tokens`): one per 28 x 28 patch after Claude's resize to 1568 px
      / 1568 patches.
  - sidecar actions: `<media>.events.json` beside a local file (only pokey `lib/browser.py` `record()` and the phone
    lanes' `events` verb; other videos: pixels only) anchors keyframes: each action's settled after-frame kept, line
    `click "Save" [pokey] k003->k004`; times = `at` - `start` (epoch ms; no `start`: file time minus duration).
  - transcribe: sidecar transcript / VTT first, else the local OpenAI-compatible STT server on speech pieces; silent tracks
    skipped.
  - vision (no model call): detector keyframes per `vidy.segmentSec` segment, listed per chunk as `keyframes (unread: run
    vidy)`; vidy reads ONLY these, in batches of `vidy.batch`. `write-vision` merges screen text + one UI line per frame
    into `vision.json` (WARN for a non-keyframe), logs frames read, image tokens, spend (kitlog `media-vision`), rebuilds
    the index; segment vidys' writes merge; `-Refresh` keeps vidy's reading.
  - build: `index.md`, 20-60 s chunks split at page changes / modals / idle, error flags; over `twoLevelOverSec` a section
    index + `index-sNN.md`.
- Analysis doc (`video_doc.py`; `evidence doc <key> -File <json> [-Item <task>] [-Mr <url>]`; kind `video-analysis`), any
  video; JSON (`answer`, `findings` required; the rest empty = left out): `answer` · `title` · `context` {`kind` `product` `environment` `location` `recorded` `item`:
  from the item and config} · `timeline` [{`t` `ref` `action` `screen` `outcome`}] · `failures` [{`t` `ref` `what` `box`
  (fractions) `errors` [{`source` `text`}]}] · `findings` · `mismatches` [{`task` `video`}] · `steps` · `questions` ·
  `confidence` `why`. Published per `media.vidy.docTarget`, linked per `.attach`; the index's `analysis doc:` line: later
  agents read it, never the video.
- Verify loop, by script (zero tokens; seconds and tokens per stage in kitlog `media-verify` / `media-tune`): after vidy's
  answer, `verify <key> -Tune` in the background:
  - `label` (oracle: every frame up to 30 fps at full resolution; a state = a screen held >= 0.3 s, judged once per hold;
    changes inside the ticker and pointer areas make no state; tiny or low-contrast changes marked ambiguous) -> the
    detector's keyframes -> `feedback`: `labels.json` beside the media, one `<state>/media/feedback.jsonl` row per miss,
    the clip in `<state>/media/corpus.json`. Perfect -> `passed`, nothing more.
  - A miss -> `tune`: coordinate descent over thresholds, block counts, settle time, coverage levels against the synthetic
    gate + corpus; at corpus recall 1.0 with every gate it applies (`<state>/media/params.json` active, a log line, a learn
    signal), else names the clips and windows one kitty (kind fix) must fix in code.
  - vidy only confirms ambiguous misses (cap `vidy.labelTokens`), never edits the detector. Media, labels, corpus,
    feedback, params stay local (`.state/`, `.runtime/`, git-ignored); the kit holds only the generator code (a test
    checks it).
- `bench`: 11 synthetic clips with exact ground truth + 6 crf-36 variants (generated into the cache, never committed).
  Gate: recall and key recall 1.0, precision >= 0.85, the 30 s loading = one event with <= 3 frames, no dark-theme toast,
  a ticking timer no event, a toast over a page change one event, no frame twice. Plus every corpus clip with cached media
  (state recall: a full keyframe in the window or one picture showing >= 98% of it); fails: a drop below its recorded
  recall, a rise over its recorded image tokens, labels' `expect` rows `{kind, t0, t1, [box], [minSec], [absent]}`, one
  frame kept twice; `-Record` stores both, never worse. Corpus keeps media for the newest `corpus.keep` clips
  (`corpus.pin`: never evicted); older ones keep labels and feedback rows, `media: evicted` (skipped; `index <link>`
  fetches again).
- Resources: one OS lock per video key (a second agent waits, then reads the same cache). STT holds lease `local-stt` (one
  job, bound to its process: a killed job frees it at once); the memory gate reserves `stt.ramGB` (kind `local-ai`); server
  not answering or a wait past `-WaitMinutes` -> "waiting for local AI", index without speech. Download, detect,
  keyframes, reads: no lease. The kit never starts or reconfigures the server: plain requests to its own settings.
Selected by: `media` set in kit.local.json.
- Config `media` (every key optional): `fetchers` (order), `jam.hosts`, `sharepoint.hosts` + `sharepoint.cookies` (`{host
  | "*": <cookies.txt path>}`: local only), `gdrive.hosts`, `jira.hosts`, `image.hosts` (`{host: <css selector>}`),
  `ytdlp.hosts`, `detect` (fps 10, edge 960, edgeHi 1280, idleSec 3, frames 24, framesPerMin 6, maxFrames 120, fillSec 8,
  fillCoverage 0.99, deltaShare 0.5: 0 = full frames only, deltaMarginPx 16, montageSec 30), `corpus` (keep 10, pin []),
  `chunk` (minSec 20, maxSec 60, sectionSec 300, twoLevelOverSec 3600), `stt` (baseUrl, model whisper-1, path
  /v1/audio/transcriptions, pieceSec 30, ramGB, maxConcurrent 1), `vidy` (model sonnet: the agent's model; batch 8 frames
  per turn; segmentSec 300; labelTokens 80000: verify phase's cap per video; docTarget report | file; attach item | none). Env `KIT_MEDIA_CONFIG`: a JSON file with a
  media object on top (tests).
- Needs: yt-dlp, ffmpeg + ffprobe, Python OpenCV + numpy, Playwright (`python -m pip install playwright`) and Chrome /
  Edge for headless grabs; optional `gws`.
- Measured (2026-10-28, one laptop): 4-8 ms per analysed frame at 960 px, selection and coverage fill included; synthetic
  recall 1.000 (crf 36 too); a 357 s dense recording: 140 keyframes (budget 59 + 81 fills), state recall 1.0; earlier
  detector 0.253 synthetic recall; STT ~5 s per request + speech length on CPU (server worker ~6.3 GB RAM loaded); index
  150-320 tokens for a 10-50 s bug video without screen text.
- Screen text (2026-10-28, 25-frame comparison set: dark tables, filters, dates, a toast, PDF previews; score = exact ids,
  amounts, dates, messages found): vidy on Sonnet 194 / 195 (99%), ~4 k tokens a frame with overhead; earlier local
  35B-A3B vision model 184 / 195 (94%), ~48 s a frame.
