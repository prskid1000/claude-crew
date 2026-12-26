# Evidence media (`pokey.py evidence`, `vidy`)
Sections: L7-21 Flow · L23-30 Fetchers · L32-44 Detect and index · L46-53 Analysis doc · L55-63 Verify loop and bench ·
  L65-71 Resources and config

Readers: vidy, any agent given a video or screenshot link (pokey "Evidence"), and kitty (detector fixes).

## Flow
- A tester's evidence link (video, screen recording, screenshot) becomes a time-indexed text index (~100 tokens per 30 s
  chunk) plus frames on demand; no agent watches a bug video whole.
- `pokey.py evidence index <link>` fetches, indexes and prints the index. Chunks marked `keyframes (unread: run vidy)` go to
  `vidy`, which reads them and writes the screen text back.
- **No vidy yet:** `board msg -Agent <you> -To coordinator -Kind question -Text "VIDY <link>: <task, its testing doc, your question>"`, end
  your turn; vidy sends you its report. Inside a workflow, or with no coordinator: read them yourself (agents/vidy.md steps 3-4).
- Later agents use its report or the index's `analysis doc:`, then (one point to check) `pokey.py evidence read-chunk <key>
  <start> <end> | -At <m:ss> -Window <s> | -AroundError [-Frames 3] [-Size 1280] [-Item <task>]` for one window's events,
  speech, screen text, unread keyframe paths and JPEG frames to Read. Unreadable: ask the tester for the file.
- Other verbs: `fetch <link>`, `frames <key> [-Segment <n>]`, `write-vision <key> -File <items>`, `feedback <key> -File
  <verify>`, `bench [-Key <k>] [-Record]`, `status`.
- Files: `kitlib/pokey/video.py` (the whole flow; `pokey.py evidence <verb>` passes through), `kitlib/crafty/lib/video.py`
  (pass-through and the `local-stt` lease), `kitlib/pokey/lib/media_grab.py` (headless stream and image grab: Playwright and
  Chrome).

## Fetchers
One pipeline serves every video. Each source has a thin fetcher (link to local file plus sidecars), tried in
`media.fetchers` order:
- `file` · `jam-public` (`<jam>.md`, `<jam>/transcript.md`, stream URL from a throw-away headless browser, yt-dlp)
- `sharepoint` (yt-dlp with a cookies file per host; none or expired gives `unreadable: re-auth needed`, never a login)
- `gdrive` (Drive / Meet recordings via `gws`) · `jira` (attachment URL, the tracker adapter's `JIRA_*` env)
- `image` (image host page: the image element, headless) · `ytdlp` (Loom, YouTube, Vimeo, ...) · `http` (direct media URL)
- `manual` (`unreadable: <reason>, ask the tester for the file`)

## Detect and index
Pixels only (cv2 + numpy + ffmpeg); the method, events and picture rules are in the docstrings of
`kitlib/pokey/video_detect.py`. Cached per video (`<runtime>/cache/media/<key>/`, key = sha of the link; a local file: of its bytes and events sidecar, so a copy shares the index); re-indexed on a
new file, pipeline version, or a change of `detect` / `chunk` / `stt` settings or `vidy.segmentSec`.
- Keyframes: a full frame (`keyframes/kNNN-*.jpg`) or a delta montage (`keyframes/mNNN-*.png`, tiles `kNNN m:ss @x,y`).
- Sidecar actions: `<media>.events.json` beside a local file (pokey `record()`, phoney `events`) anchors keyframes, line
  `click "Save" [pokey] k003->k004`.
- Speech: a sidecar transcript / VTT first, else the local STT server; silent tracks skipped.
- Vision (no model call): keyframes per `vidy.segmentSec` segment, listed per chunk as `keyframes (unread: run vidy)`; vidy
  reads ONLY these, in batches of `vidy.batch`. `write-vision` merges screen text + one UI line per frame into
  `vision.json` (WARN for a non-keyframe) and rebuilds the index; segment vidys' writes merge; `-Refresh` keeps vidy's reading.
- Index: `index.md`, chunks split at page changes / modals / idle, error flags; long videos get a section index +
  `index-sNN.md`.

## Analysis doc
- `video_doc.py`; `evidence doc <key> -File <json> [-Item <task>] [-Mr <url>]`; kind `video-analysis`, any video.
- JSON (`answer`, `findings` required; the rest empty = left out): `answer` · `title` · `context` {`kind` `product`
  `environment` `location` `recorded` `item`} · `timeline` [{`t` `ref` `action` `screen` `outcome`}] · `failures` [{`t`
  `ref` `what` `box` (fractions) `errors` [{`source` `text`}]}] · `findings` · `mismatches` [{`task` `video`}] · `steps` ·
  `questions` · `confidence` `why`. A finding: {`t` `ref` `mark` (`seen` on that frame | `guessed`) `text`}.
- Published per `media.vidy.docTarget`, linked per `.attach`; the index's `analysis doc:` line: later agents use
  its findings, keep each mark, and open the named frame when the look of the screen matters.

## Verify loop and bench
- It runs by script (zero tokens; kitlog `media-verify` / `media-tune`): after vidy's answer, `verify <key> -Tune` runs in
  the background.
- `label` (every frame) is compared with the detector's keyframes; each miss is recorded (`<state>/media/`). A miss runs
  `tune`: its params apply only at corpus recall 1.0 with every gate passing; else it names the clips and windows a kitty
  (kind fix) must fix in code.
- vidy only confirms ambiguous misses (cap `vidy.labelTokens`), never edits the detector. Media, labels, corpus, feedback,
  params stay local (git-ignored); the kit holds only the generator code (a test checks it).
- `bench`: synthetic clips plus every cached corpus clip (gate: `kitlib/pokey/video_bench.py`).

## Resources and config
- One OS lock per video key (a second agent waits, then reads the same cache). STT holds lease `local-stt` (one job, bound
  to its process); the memory gate reserves `stt.ramGB` (kind `local-ai`). A silent server or a wait past `-WaitMinutes`
  prints "waiting for local AI" and indexes without speech. The kit never starts or reconfigures the STT server.
- Config: `media` in kit.local.json, every key optional; keys and defaults: `DEFAULTS` in `kitlib/pokey/video.py`.
  `sharepoint.cookies` (`{host | "*": <cookies.txt path>}`): local only. Env `KIT_MEDIA_CONFIG`: a media JSON file (tests).
- Needs: yt-dlp, ffmpeg + ffprobe, Python OpenCV + numpy, Playwright and Chrome / Edge for headless grabs; optional `gws`.
