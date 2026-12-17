# SwingLab

An experimental iPhone golf swing analyzer built in the existing **AstraGolf.xcodeproj**. The app’s display name is SwingLab; change `AppIdentity.name` and `CFBundleDisplayName` to rename it. Minimum iOS version: **18.0**. No accounts or app-embedded API keys.

Import a MOV/MP4, trim it, optionally describe the swing, and review a native structured report alongside frame-steppable video. Local Vision landmarks support overlays and deterministic backend measurements. **Mock Analysis is enabled by default and works without a server or OpenAI credentials.** Mock coaching is visibly simulated; locally detected skeletons are real detections.

## Quick start

### iOS

1. Open `AstraGolf.xcodeproj` in Xcode 26 or newer and select the **AstraGolf** scheme.
2. Select an iPhone simulator running iOS 18 or later. For a physical phone, select your development team under Signing & Capabilities.
3. Run. Choose **Analyze a Swing**, import a video, trim to the swing, then **Analyze swing**.
4. Leave Mock Analysis enabled for an offline demonstration. Saved reports appear on the home screen; swipe a card to delete its report and video.

The included `test-video.mp4` is a generated 60 FPS test pattern, **not a golf swing**. The debug-only `--ui-test-video` launch argument selects it for automated tests. Normal launches use PhotosPicker. The system picker grants access to the chosen item; the app copies the received file before the picker’s temporary URL expires.

### Backend

Install Python 3.12+ and FFmpeg/FFprobe. On macOS:

```sh
brew install python@3.12 ffmpeg
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.lock
cp .env.example .env
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

`requirements.lock` records the versions tested here. `requirements.txt` contains supported version ranges for deliberate upgrades. The current workspace also has a project-local Python 3.12 environment already installed at `backend/.venv`; it is ignored by Git.

Check [health](http://localhost:8000/health) and the [interactive API reference](http://localhost:8000/docs). Health reports credential/tool availability, never the key. The service uses a **single worker**, in-memory jobs, and temporary files. It is not durable across restarts.

### Live Astra analysis

Set `OPENAI_API_KEY` in **backend/.env**, restart the backend, then turn off **Mock Analysis** in the app’s developer settings. Keep `OPENAI_MODEL=gpt-6.3-astra`. Confirm the in-app transmission disclosure before starting. The API key stays on the backend.

**Mode N (native, the default)** lets GPT-6.3 Astra's own video understanding do the analysis: the request carries the video, the user's swing context, the native prompt (`backend/app/prompts/swing-coach-native-1.0.txt`) and the strict report 1.1 schema, and nothing else: no function tools, pose data or coaching library. `NATIVE_VIDEO_EXECUTION` picks how Astra sees the video:

- `server` (default): the clip is uploaded to OpenAI Files (`purpose=user_data`) and referenced with `input_video_reference` / `video_read` `execution: server`, so OpenAI decodes and samples it. The file is deleted when the job ends, including after a correction round.
- `client`: the backend answers Astra's `video_read_call` requests itself with FFmpeg-decoded frames (see below). Use this when you need guaranteed real 60 fps frames. Still no function tools.

If the selected execution fails, the error is shown. Native mode never falls back to the other execution or another mode.

Report 1.1 keeps the 1.0 structure and adds a `native` block: per-position body and club notes, the key moments Astra inspected closely, club observations (shaft plane, clubface, path, low point, strike), body observations (posture, pivot, sequencing, weight shift, head, arms, wrists, balance), ball flight and impact sound, tempo in frames and clip time, camera and capture notes with filming tips, what it could not see, and a free-form `coach_notes` narrative. Native validation only checks structure (IDs, references, timestamps inside the clip, position order). Cosmetic problems are fixed and logged as `Report cleanup:` warnings. Structural problems get one correction round. The measurement and prose-number rules apply only to the tool modes.

**Modes A/B/C** stay available for comparison. They use **client-executed** native video: the request carries `input_video_reference` and the `video_read` tool with `execution: client`. Hosted (`execution: server`) video_read is rejected by the API when combined with custom function tools (`400 invalid_value: Hosted video preview cannot be combined with tools that require a client handoff`, observed 2026-12-16). When the model asks for metadata or a segment, the backend decodes the real frames with FFmpeg at the requested interval, fps, crop and size, reports the clip's actual frame timestamps, and returns optional WAV audio. `MAX_FRAMES_PER_VIDEO_READ` (default 120) bounds each read. Validated custom function calls and a strict structured report use the Responses API. It never substitutes an image-only request or silently switches to mock mode.

**Nothing paid for is discarded.** Each live run writes `backend/diagnostics/<time>-<id>.json` (gitignored): the job snapshot and diagnostics (per-round usage, latency and activity, every video read request and its delivered frame timestamps), any rejected reports, and `api_archive`: every request (minus the static instructions and schema) and every raw response, with image and audio data replaced by placeholders, plus the raw report text, kept even when it fails to parse.

Each analysis runs only the selected mode and effort. Responses are linked using `previous_response_id`; developer instructions are resent. Hosted response retention follows OpenAI’s account/API policies; deleting a file is not a claim that all API records have been erased.

## Connecting a physical iPhone

- Connect the Mac and iPhone to the same trusted Wi-Fi network.
- Run the backend with `uvicorn app.main:app --host 0.0.0.0 --port 8000` on that private network.
- Set the app’s Backend base URL to `http://your-mac.local:8000` or the Mac’s private LAN IP, such as `http://192.168.1.20:8000`. `localhost` on the phone refers to the phone.
- Allow SwingLab’s local-network permission and allow the Python server through the Mac firewall. Check that the network does not isolate Wi-Fi clients.
- Debug builds allow local networking; the client rejects plaintext HTTP to public hosts. Release builds require HTTPS. Keep the development backend off public networks: it has no authentication.

## Features and behavior

- Native import, preview, trim, playback speeds, timestamp scrubbing, sample-based frame stepping, evidence/position navigation, and synchronized overlays.
- Optional camera angle, handedness, club, handicap, miss, ball flight, strike, concern, and notes.
- Actual preparation, pose, upload, backend analysis, validation and saving stages; no invented percentage progress. Cancellation retains the selected source for retry.
- P1–P10 position framework, summary, strengths, priority/secondary findings, possible contributors, alternatives, measurements, drills, success criteria and limitations.
- Atomic local JSON/video history, deletion, reanalysis as a new saved record, and full JSON export including diagnostics and poses.
- Modes **N** native video only (default), **A** native video plus timing tools, **B** video plus pose measurements, **C** full tools plus provisional coaching library. Default high reasoning. Supported efforts: low, medium, high, xhigh, max.
- Eleven analysis-scoped tools, with finite/typed arguments, bounded time series, a tool-result ledger and recoverable unavailable results. See [architecture](docs/architecture.md).
- Twenty provisional swing tendencies and twenty targeted drills in `backend/app/knowledge/coaching-v1.json`. They have not been professionally validated.

## Testing

From the repository root:

```sh
backend/.venv/bin/python -m pytest backend/tests -q
swift test
xcodebuild -project AstraGolf.xcodeproj -scheme AstraGolf \
  -configuration Debug -destination 'generic/platform=iOS' \
  CODE_SIGNING_ALLOWED=NO build
```

The Swift package runs the production Foundation-only geometry, Codable and persistence code through XCTest on macOS. Xcode’s scheme additionally contains iOS media integration tests and a UI test:

```sh
xcodebuild -project AstraGolf.xcodeproj -scheme AstraGolf \
  -destination 'platform=iOS Simulator,name=iPhone 16 Pro,OS=18.2' \
  SWINGLAB_TEST_BACKEND=http://localhost:8000 \
  CODE_SIGNING_ALLOWED=NO test
```

Choose an installed simulator shown by `xcrun simctl list devices available`. Start the backend first to include the URLSession multipart integration test. Without `SWINGLAB_TEST_BACKEND`, only that networking test is skipped. Test traffic explicitly selects backend mock mode and never incurs OpenAI charges. The UI test uses a synthetic video to exercise preparation, Vision invocation, report rendering, saving and reopening; it does not establish golf pose accuracy or test the system PhotosPicker UI.

Backend tests cover geometry, camera/pose gating, tools, schemas, forged measurements/references, timestamps, upload limits, real FFprobe decoding, 60 FPS preservation, jobs, cancellation, failure cleanup, OpenAI request serialization, multiple function calls, refusals, iteration/tool limits and cost accounting. See [verification](docs/verification.md) for results and remaining verification work.

Regenerate the shared schema and synchronized fixtures after contract changes:

```sh
backend/.venv/bin/python scripts/generate_contracts.py
```

## Smoke test and comparisons

With the backend running, a no-cost smoke test through the actual HTTP API:

```sh
backend/.venv/bin/python scripts/analyze.py AstraGolf/Resources/test-video.mp4 \
  --output evaluation-results/mock.json
```

For a **real swing**, supply a prepared MP4/MOV whose timeline begins at zero and whose duration is within the backend limit. This command initiates a paid live run:

```sh
backend/.venv/bin/python scripts/analyze.py /absolute/path/swing.mp4 \
  --live --mode N --effort high --output evaluation-results/live.json
```

Optional `--poses` and `--context` accept standalone JSON or the app’s exported JSON. Poses must belong to this **exact trimmed video**, with the same orientation and timestamps. Without poses, modes B/C correctly return unavailable pose measurements while continuing native video analysis.

Compare the same video across all modes explicitly:

```sh
backend/.venv/bin/python scripts/evaluate.py /absolute/path/swing.mp4 \
  --live --poses /absolute/path/export.json --context /absolute/path/export.json \
  --output evaluation-results/experiment/analysis.json
```

This makes **four paid runs** (modes N, A, B, C) when `--live` is present; `--modes N,C` limits it. Omit `--live` to test the harness with simulated reports. Each mode’s JSON and `comparison.json` are saved separately. Results include latency, model/effort, token usage, delivered video-frame metadata when available, tool activity, evidence references and validation failures. Automated evidence coverage means reference integrity, **not proven coaching accuracy**. Follow the [human evaluation protocol](docs/evaluation.md).

## Configuration and cost

`backend/.env.example` lists configurable timeouts, tool/iteration/output limits, media size/duration, concurrency, job TTL and executable paths. Timeouts default to 600 s per OpenAI request and 780 s per analysis, because a request that times out is still billed and its report lost; the app waits up to 900 s. Defaults allow 50 MB and 12 seconds, with a 0.5-second minimum. This deliberately tolerates slightly incomplete/longer clips while encouraging roughly 2–10 seconds. Source import allows up to 500 MB and two minutes before trimming; oversized prepared exports fail with an actionable message.

Costs stay unavailable until `INPUT_PRICE_PER_MILLION`, `CACHED_INPUT_PRICE_PER_MILLION`, and `OUTPUT_PRICE_PER_MILLION` are configured. The estimate uses uncached input, cached input and output token totals across all calls. Reasoning tokens are already part of output tokens and are not charged twice. This is a configurable token-cost estimate, not a billing guarantee; special tiers, cache writes, long-context changes and any separate tool charges need additional accounting. Verify rates for your account before use.

## Docker and deployment boundary

```sh
cd backend
docker build -t swinglab-backend .
docker run --rm --env-file .env -p 127.0.0.1:8000:8080 swinglab-backend
```

The image runs as a non-root user and accepts `PORT` for eventual Cloud Run use. Docker execution was not tested in this environment. Before any hosted deployment, add authentication, durable job storage/queue, durable media handling, request-level admission controls and suitable retention policies. The current in-memory background-task design is not safe for multi-instance production or CPU-suspended request-only runtimes.

## Known limitations and next work

- No live OpenAI request, real-golfer recording, physical iPhone or expert coaching validation was available during implementation. A successful mock run does not prove live model access or golf-analysis quality.
- Single-view 2D poses are projected observations, not biomechanical ground truth. Multiple people and large subject jumps are flagged rather than choosing a golfer automatically. Club and ball tracking are not implemented.
- Physical capture timing is conservatively unknown after import/export. Physical tempo is withheld; playback timestamps remain usable for navigation. Retimed source segments are flagged when AVFoundation exposes them.
- Address-normalized measurements require a visible address timestamp and reliable torso landmarks. Unknown camera views disable camera-specific metrics. Reference lines require matching camera context and available landmarks.
- The backend rejects typed measurement forgery and common numerical claims in prose. It cannot prove the semantic truth of every qualitative conclusion or detect all numeric claims written in words. Human review remains necessary.
- Cancellation is best effort once a remote request has begun; it may still incur charges. A network loss before the upload response can leave an unobserved backend job, bounded by its timeout and TTL.
- The PhotosPicker path preserves the provider’s current video representation. Flattened slow-motion edits cannot always be reversed. Export checks reject unexpected high-frame-rate loss rather than presenting interpolated evidence.
- Next priorities: real paired-view instructor-reviewed evaluation, pose identity continuity and quality tuning, physical-device testing of slow-motion/variable-frame-rate recordings, native-video account compatibility testing, and a future club/ball tracking service behind the existing analysis/tool boundary.

Official API and Apple references consulted are recorded in [API notes](docs/api-notes.md). The project retains the existing source directory and bundle identifier; no XcodeGen installation is required.
