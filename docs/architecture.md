# Architecture and contracts

## Boundaries

`AstraGolf/Features/AppModel.swift` coordinates preparation, Vision, network/mock analysis and saving. Services own their work; views render typed report objects. All decoding and inference runs in dedicated actors, not on the main actor. The current local pipeline samples about 30 actual video frames per playback second, while preserving the prepared video’s captured frame resolution for native video reads, which the backend decodes on request.

`VideoProcessingService` copies/transcodes a selected trimmed clip into MP4, checks size/timing and extracts original presentation timestamps. `PoseEstimationService` generates correctly oriented frames sequentially and runs `VNDetectHumanBodyPoseRequest`. `SwingMeasurementService` on iOS supplies geometry and display mapping. The backend measurement service calculates report metrics authoritatively and records their provenance. No custom learned models, third-party iOS packages or arbitrary drawing code are used.

The backend separates FastAPI validation, in-memory jobs, media probing/remux, deterministic geometry, an analysis-specific tool registry, the OpenAI adapter and report validation. Prompts, schema and knowledge data are versioned separately. A future tracking service can add club/ball observations to each analysis and register new tools without changing the job or report presentation boundaries.

## Coordinates and timing

- Coordinates are normalized to the **correctly oriented image**, origin top-left, x rightward and y downward. Vision’s y coordinate is explicitly inverted after AVFoundation applies the source track transform, including reflection.
- Angle/distance mathematics uses `(x * orientedWidth / orientedHeight, y)` to avoid aspect-ratio distortion.
- The player uses aspect-fit rendering; overlay mapping includes the actual letterboxed rectangle. A pose is only displayed within 75 ms of its actual source frame. Ambiguous/missing detections and low-confidence landmarks are excluded. Raw low-confidence points remain in stored data for diagnosis.
- Address normalization uses shoulder-center to pelvis-center distance at an explicitly supplied P1 timestamp. No first-frame assumption is made. Centers require both component landmarks. No physical lengths are inferred.
- `left_elbow`, `right_elbow`, `left_knee`, `right_knee` report projected flexion as `180 − internal joint angle`; zero represents straight. Torso inclination is signed from image vertical; shoulder/pelvis line inclination uses an unoriented line in `[-90,90)` from image horizontal.
- Hip-depth displacement is a signed screen-x pelvis proxy for a down-the-line view, not anatomical depth. Screen side changes its sign. Head/pelvis/hand displacement magnitudes use address torso lengths. Relative hand height is positive above pelvis height.
- Timestamps are playback seconds from the **prepared trimmed upload**, shared by player, pose frames, tools and report. FFprobe independently verifies sample alignment and oriented dimensions. The original full-resolution frame sequence is available to native video reads; tools never pretend a local path is visible to the model.
- Retiming may be exposed by AVFoundation track segments, but capture time is not independently calibrated. Tempo values therefore remain null unless verified timing is supplied by a future trusted capture pipeline. The present HTTP upload path does not trust a client’s claim of capture verification.
- No smoothing or automatic interpolation is applied. A small-gap interpolation helper is unit-tested but is not used to fill evidence gaps.

## REST API

`GET /health`: basic status, credential presence, decoder availability and media limits.

`POST /v1/analyses`: multipart `video` file and JSON strings `context`, `poses`, `metadata`, `configuration`. Returns HTTP 202 with an analysis UUID and snapshot. Missing credentials for an explicitly live run yield 503; malformed metadata yields 422; excessive bodies yield 413; active-job capacity yields 429. Media bytes are independently decoded in the preparing stage; invalid media produces a failed job with an actionable error.

`GET /v1/analyses/{id}`: current snapshot. States: queued, preparing, analyzing, validating, completed, failed, cancelled. Includes stage, nullable report/error and separate diagnostics.

`DELETE /v1/analyses/{id}`: cancel practical work, await cleanup, erase retained report/tool data and remove the registry entry. Returns a cancelled snapshot; subsequent GET returns 404.

All tool access is confined to the current `ToolRegistry`. No tools accept filenames, analysis IDs, URLs, code or arbitrary expressions. Subprocesses use argument lists and local-only protocol whitelists. Uploaded names/MIME types are ignored. The service never logs uploaded video data or keys. Terminal media files are removed immediately; terminal job snapshots expire after the configured TTL and are reaped on subsequent requests.

## Analytical tools

| Tool | Behavior |
|---|---|
| `get_video_metadata` | Verified oriented dimensions, duration, rates, audio and timing caveats |
| `get_frame_metadata` | Nearest actual decoded frame ID/time, no inaccessible image path |
| `get_pose_at_time` | Nearest reliable pose, actual timestamp and delta |
| `get_pose_series` | Bounded landmark trajectories, no gap interpolation |
| `get_joint_angle` | Projected elbow/knee flexion |
| `get_landmark_displacement` | Signed x/y or unsigned displacement with explicit address baseline |
| `get_measurement_series` | All supported projected torso/line/joint/displacement/hand-height metrics |
| `get_pose_quality` | Coverage, missing joints, confidence, unreliable samples and gaps |
| `get_tempo` | Position-time durations/ratio only with verified capture timing |
| `lookup_swing_tendency` | Up to five provisional library matches |
| `lookup_drills` | Up to five drills matched to specific tendency IDs |

Mode N exposes no function tools at all: Astra's native video understanding does the whole analysis. Mode A exposes only metadata/frame timing tools. Mode B adds pose/measurement tools; C adds the library. Tool argument schemas are Pydantic-generated strict JSON schemas. Series return at most 120 samples; serialized outputs are bounded to 64 KB. An unknown tool or invalid argument yields a typed unavailable result, allowing the model to revise its request. Max calls and iterations terminate with a recoverable error; no unvalidated partial report is presented as complete.

## Report integrity

The versioned authoritative schemas are `shared/schemas/report-1.0.json` (modes A/B/C) and `report-1.1.json` (mode N: 1.0 plus the `native` observation block), generated from Pydantic. Native validation fixes cosmetic problems with a warning and checks only structure; the measurement-provenance and prose-number rules below apply to the tool modes. Swift Codable types mirror it. `strengths`, `primary_improvement` and `secondary_improvements` are **finding IDs**. Finding/evidence/measurement/drill/position IDs resolve within the current report. Measurements must exactly match an actual successful current-analysis tool result, including confidence/method/limitations, not just the numeric value.

Backend validation checks unique IDs, ordering, finite values, time bounds, uncertainty intervals, enum values, references, pose annotation availability, measurement provenance, and a heuristic for unsupported numeric biomechanics in prose. Native-video activity must exist for a live report. Requested reads and delivered outputs are paired by call ID. Missing output payloads imply **unknown** coverage, which is disclosed in the report; requested FPS is never recorded as actual delivered frame coverage.

Diagnostics retain call arguments/results for reproducibility but omit video image/audio payloads. They contain model, prompt/schema version, mode/effort, response IDs, latency, token counts, cost estimate, read metadata, tool results, validation issues and warnings. Simulated state is backend/app-generated metadata and cannot be selected by model text.

## Persistence and cancellation

Each saved iOS analysis has a UUID directory containing `record.json`, `video.mp4` and an optional thumbnail. Writes stage into a pending directory, then atomically move into history. Reanalysis produces a separate record and retains the previous one. A failed live request never replaces the source video or creates a simulated result.

The backend is intentionally single-process. A durable implementation should replace `JobService` with a queue/store and add authenticated ownership, while keeping analysis/tool interfaces. For Cloud Run, requests alone cannot be relied on to keep background CPU active after the POST returns; use a durable worker architecture or explicitly provisioned CPU plus durable state.
