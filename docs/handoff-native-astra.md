# Handoff: add a native-only Astra analysis mode (maximum information from GPT-6.3 Astra)

You are picking up work on SwingLab (repo: AstraGolf), an iPhone golf swing analyzer with a Python FastAPI backend.
Read `README.md`, `docs/architecture.md` and `docs/api-notes.md` first, then this whole file before changing anything.

## The goal (this was lost along the way, keep it central)

The point of this project is to let **GPT-6.3 Astra's native video understanding do the analysis**. The existing
modes A/B/C wrap Astra in local pose landmarks, 11 custom measurement tools, a coaching library and a strict prose
validator. That machinery is what has caused every live failure so far. The owner wants:

1. A **native-only mode**: Astra watches the clip and coaches it. No custom function tools, no pose data, no
   coaching library in the request.
2. **As much information from Astra as possible**: richest possible report, and keep everything the API returns
   (diagnostics, video-read metadata, usage), so nothing paid for is ever discarded.
3. Keep modes A/B/C working as opt-in alternatives for later comparison. Make native the default.

The user is the developer, right-handed, films **down-the-line** (camera behind the golfer's right side, target in
the background), runs everything personally (not shipped to others), and pays per run. Be cost-conscious.

## Current state (all uncommitted on `main`; ask the user before committing)

Last commit: `6954479 Implementation with no backend yet.` Changes since then in this session:

- `backend/app/services/client_video.py` (new): **client-executed** `video_read`. FFmpeg decodes the frames the model
  requests (interval, fps, size, crop `{x,y,width,height}`) at real frame timestamps, with optional WAV audio.
  Answers `video_metadata_call` with `video_metadata_call_output`.
- `backend/app/services/openai_service.py`: request loop uses client video plus function tools; per-round logging;
  when round/tool budget runs out it forces a final report (`tool_choice: none` + a finalize message);
  `repair()` = one correction round when validation rejects a report. The Files upload was removed (client mode
  needs none). The original hosted-mode code (Files upload `purpose=user_data`, `file_id`, file deletion) is in
  git history: `git show 6954479:backend/app/services/openai_service.py`.
- `backend/app/services/job_service.py`: logs real OpenAI errors (status/code/request_id/message); logs a one-line
  summary per live run; saves diagnostics JSON (no media) plus any `rejected_reports` to `DIAGNOSTICS_DIR`
  (`backend/diagnostics/`, gitignored); one correction round on validation failure.
- `backend/app/services/validation_service.py`: numbers in prose with a seconds unit are allowed when they match a
  report timestamp; rejection messages quote the offending field and text.
- `backend/app/config.py` / `.env.example`: `MAX_FRAMES_PER_VIDEO_READ=120`, `DIAGNOSTICS_DIR`, prices
  (input $8, cached $0.40, output $40 per 1M tokens).
- `scripts/check_key.py`: free key + model-access check (GET model only).
- Tests: `backend/.venv/bin/python -m pytest backend/tests -q` → 61 passing. Keep them passing; tests must never
  make paid calls.

## Verified API facts (live, 2026-12-16)

- Model `gpt-6.3-astra`, Responses API. Key works (`scripts/check_key.py` passes).
- **Hosted video + custom function tools is rejected**: `400 invalid_value`, param `tools`: "Hosted video preview
  cannot be combined with tools that require a client handoff." Zero tokens billed.
- **Client video + function tools works live.** Observed: the model first emits `video_metadata_call`
  (type name confirmed), then `video_read_call` items with `start_seconds`, `end_seconds`, `modalities`,
  `frames: {fps, size: {width,height}, crop?}`. It chose 12 fps full-clip overview, then repeated 60 fps reads with
  crops around takeaway, transition, impact. Crop as `{x,y,width,height}` was accepted.
- Strict `text.format` json_schema output was produced (the final report parsed into `Report`).
- Last full run (mode C, effort high, 1.76 s clip): 12 responses, 7 video reads, 14 tool calls, 254K input tokens
  (182K cached), 6K output, about $0.89, 157 s. It then failed the prose-number validator (since fixed, not yet re-run).
  Cost was dominated by uncached new frame tokens across rounds.
- Docs: https://developers.openai.com/api/docs/models/gpt-6.3-astra and
  https://developers.openai.com/api/docs/guides/tools-video-understanding (hosted: Files `user_data` upload,
  `{"type":"input_video_reference","execution":"server","file_id":...}`, tool `{"type":"video_read","execution":"server"}`;
  hosted outputs `video_read_call` + `video_read_call_output` with `output.frames[].timestamp_seconds`;
  "no separate fee for a video read", you pay for frames/audio processed at input rates).
- **Untested**: hosted video + strict json_schema with no function tools (expected to work: the error was only about
  client-handoff tools). Also unknown: what fps hosted mode samples on its own.

## What to build

1. **New mode `N` (native)**, default in backend `AnalysisConfig`, the Swift `Contracts.swift` default
   (`var mode = "C"` today) and the `SettingsView.swift` picker (label it clearly, e.g. "Native video only").
   - Request: hosted video (`execution: server`, Files upload `user_data`, delete the file afterwards; restore from
     git history), **no function tools**, no pose data, no coaching library, user swing context included.
   - Add a setting `NATIVE_VIDEO_EXECUTION=server|client`. `client` = existing client decoder with no function tools,
     which guarantees access to real 60 fps frames. Default `server`; if it fails, surface the error (project rule:
     never silently fall back or switch modes).
   - Single-turn in server mode, but keep handling multiple rounds generically (client mode will have read rounds).
   - Its own prompt file (e.g. `backend/app/prompts/swing-coach-native-1.0.txt`). Ask Astra to inspect the whole clip
     and then look closely at the key moments itself (transition, delivery, impact, release) at the highest temporal
     detail it can, use the audio for impact timing if available, and say what it could not see.
2. **Maximum information from Astra**:
   - Extend the report schema for native mode (or add a v1.1) so Astra can return everything it can observe:
     per-position (P1 to P10) detailed observations with timestamps and confidence; club observations (shaft plane,
     clubface, path, low point, strike) as qualitative visual judgments; body (posture, pivot, sequencing, weight
     shift, head, arms, wrists, balance); ball flight and impact sound if visible/audible; tempo in frames or clip time
     (not physical seconds, capture timing is unknown); the camera/view quality; top priorities, drills, and a free-form
     `coach_notes` narrative. Keep it strict-schema-compatible (all fields required, nullable for unknown).
   - Update the Swift `Contracts.swift` decoding and `ResultsView.swift` so the app actually shows the new content.
     Run `scripts/generate_contracts.py` after contract changes (synchronizes the shared schema and three mock fixtures).
   - Save **everything** non-media: full raw response JSON (minus image/audio data URLs), the raw report text, every
     video_read request/coverage, usage per round, into the diagnostics file. Never lose a paid report: if parsing or
     validation fails, the raw text must still be saved.
   - Use high reasoning effort by default for native; expose effort in settings as today. Set `MAX_OUTPUT_TOKENS` high
     enough for the richer report (currently 12000; the last report used about 6K).
3. **Validation for native mode**: keep structural checks (IDs, references, timestamps inside the clip, position
   order). The measurement/prose-number rules do not apply when no tools ran. Never fail a whole paid run on a
   cosmetic issue: prefer a warning or the existing one-round `repair()`.
4. Tests (mocked transports only): native request shape (server and client variants, no function tools, Files
   upload and delete for server), multi-round client reads without tools, raw-text preservation on parse failure,
   schema round-trip. Update README "Live Astra analysis" and `docs/api-notes.md`.

## How the user tests

- Backend on the Mac: `cd backend && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000` (restart after code
  changes; there is no reload). The iPhone app's backend URL points at the Mac's LAN address on port 8000.
- The user runs live analyses from the phone with Mock Analysis off. **Do not run paid live calls yourself without
  asking**; free checks (tests, `scripts/check_key.py`, local FFmpeg work) are fine.
- Test clip: `IMG_6539.mov` in the repo root (gitignored): 1.76 s, 1080x1920, 60 fps, with audio, DTL, impact about
  1.0 s.
- After a run, read the terminal round logs and the newest file in `backend/diagnostics/`.

## Deliverable

Native mode working end to end from the phone, then report to the user: what Astra returned, cost and latency from
diagnostics, and how it compares with the previous mode C run (about $0.89, 157 s).
