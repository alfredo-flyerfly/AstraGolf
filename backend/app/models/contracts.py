"""Versioned wire contract. Coordinates: oriented image, top-left, x/right y/down."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

Finite = Annotated[float, Field(allow_inf_nan=False)]
Time = Annotated[Finite, Field(ge=0)]
Confidence = Annotated[Finite, Field(ge=0, le=1)]
Camera = Literal['down_the_line', 'face_on', 'other', 'unknown']
Hand = Literal['right', 'left', 'unknown']
Club = Literal['driver', 'fairway_wood', 'hybrid', 'iron', 'wedge', 'unknown']
PositionID = Literal['P1', 'P2', 'P3', 'P4', 'P5', 'P6', 'P7', 'P8', 'P9', 'P10']
LandmarkID = Literal['nose', 'neck', 'left_shoulder', 'right_shoulder', 'left_elbow', 'right_elbow', 'left_wrist', 'right_wrist', 'left_hip', 'right_hip', 'left_knee', 'right_knee', 'left_ankle', 'right_ankle', 'shoulder_center', 'pelvis_center', 'hand_center']


class Model(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class SwingContext(Model):
    camera_angle: Camera = 'unknown'
    handedness: Hand = 'unknown'
    club_type: Club = 'unknown'
    specific_club: str = Field('', max_length=80)
    handicap: Finite | None = Field(None, ge=-10, le=54)
    typical_miss: str = Field('', max_length=500)
    ball_flight: str = Field('', max_length=500)
    strike_quality: str = Field('', max_length=500)
    concern: str = Field('', max_length=1000)
    notes: str = Field('', max_length=2000)


class AnalysisConfig(Model):
    # N: native video only (no function tools, poses or library). A/B/C: tool-assisted comparison modes.
    mode: Literal['N', 'A', 'B', 'C'] = 'N'
    reasoning_effort: Literal['low', 'medium', 'high', 'xhigh', 'max'] = 'high'
    mock: bool = False


class Landmark(Model):
    id: LandmarkID
    x: Annotated[Finite, Field(ge=0, le=1)]
    y: Annotated[Finite, Field(ge=0, le=1)]
    confidence: Confidence


class PoseFrame(Model):
    timestamp: Time
    frame_id: str
    landmarks: list[Landmark] = Field(max_length=17)
    quality: Literal['good', 'partial', 'missing', 'ambiguous']

    @model_validator(mode='after')
    def unique(self):
        if len({p.id for p in self.landmarks}) != len(self.landmarks):
            raise ValueError('Duplicate landmarks')
        return self


class PoseSeries(Model):
    coordinate_system: Literal['oriented_top_left_normalized'] = 'oriented_top_left_normalized'
    frames: list[PoseFrame] = Field(default_factory=list, max_length=1800)
    warnings: list[str] = Field(default_factory=list, max_length=30)

    @model_validator(mode='after')
    def ordered(self):
        if any(b.timestamp <= a.timestamp for a, b in zip(self.frames, self.frames[1:])):
            raise ValueError('Pose timestamps must be strictly increasing')
        return self


class VideoMetadata(Model):
    duration: Annotated[Finite, Field(gt=0)]
    width: int = Field(gt=0, le=8192)
    height: int = Field(gt=0, le=8192)
    nominal_fps: Annotated[Finite, Field(ge=0, le=1000)]
    effective_fps: Annotated[Finite, Field(ge=0, le=1000)]
    frame_timestamps: list[Time] = Field(default_factory=list, max_length=60000)
    rotation_degrees: Finite = 0
    has_audio: bool = False
    timing_basis: Literal['unknown', 'capture_verified'] = 'unknown'
    timing_notes: list[str] = Field(default_factory=list, max_length=20)
    complete_swing: bool | None = None


class Interval(Model):
    start: Time
    end: Time

    @model_validator(mode='after')
    def ordered(self):
        if self.end < self.start:
            raise ValueError('Reversed interval')
        return self


class Point(Model):
    x: Annotated[Finite, Field(ge=0, le=1)]
    y: Annotated[Finite, Field(ge=0, le=1)]


class Annotation(Model):
    kind: Literal['line', 'point', 'angle', 'text', 'landmark', 'reference_line']
    points: list[Point]
    landmarks: list[LandmarkID]
    label: str


class Position(Model):
    id: PositionID
    timestamp: Time | None
    uncertainty: Interval | None
    confidence: Confidence
    description: str
    observations: list[str]
    evidence_ids: list[str]
    visible: bool


class Measurement(Model):
    id: str
    metric_type: str
    name: str
    value: Finite | None
    unit: str
    timestamp: Time | None
    interval: Interval | None
    calculation_method: str
    camera_requirements: list[Camera]
    confidence: Confidence
    landmark_ids: list[LandmarkID]
    limitations: list[str]
    source_tool_result_id: str


class Evidence(Model):
    id: str
    source_type: Literal['native_video', 'deterministic_measurement', 'pose_tracking']
    timestamp: Time | None
    interval: Interval | None
    position_id: PositionID | None
    observation: str
    measurement_ids: list[str]
    relevant_landmarks: list[LandmarkID]
    confidence: Confidence
    annotations: list[Annotation]


class Finding(Model):
    id: str
    title: str
    category: Literal['address', 'backswing', 'transition', 'downswing', 'impact', 'follow_through', 'overall']
    finding_type: Literal['strength', 'improvement', 'observation']
    description: str
    confidence: Confidence
    priority: int = Field(ge=1, le=10)
    position_ids: list[PositionID]
    evidence_ids: list[str]
    potential_causes: list[str]
    alternative_explanations: list[str]
    performance_effects: list[str]
    recommended_correction: str
    drill_ids: list[str]


class Drill(Model):
    id: str
    title: str
    purpose: str
    instructions: list[str]
    repetitions: str
    equipment: list[str]
    success_criteria: list[str]
    finding_ids: list[str]


class VideoQuality(Model):
    rating: Literal['good', 'limited', 'poor']
    limitations: list[str]
    complete_swing: bool | None


class Report(Model):
    schema_version: Literal['1.0']
    analysis_id: str
    summary: str
    camera_angle: Camera
    handedness: Hand
    club_type: Club
    video_quality: VideoQuality
    positions: list[Position]
    strengths: list[str]
    primary_improvement: str | None
    secondary_improvements: list[str]
    findings: list[Finding]
    measurements: list[Measurement]
    evidence: list[Evidence]
    drills: list[Drill]
    practice_focus: str
    follow_up_questions: list[str]
    analysis_limitations: list[str]


class Judgment(Model):
    """A qualitative visual/audio judgment. assessment is null when it could not be observed."""
    assessment: str | None
    confidence: Confidence
    timestamp: Time | None
    interval: Interval | None


class ClubObservations(Model):
    shaft_plane: Judgment
    clubface: Judgment
    club_path: Judgment
    low_point: Judgment
    strike: Judgment
    notes: list[str]


class BodyObservations(Model):
    posture: Judgment
    pivot: Judgment
    sequencing: Judgment
    weight_shift: Judgment
    head: Judgment
    arms: Judgment
    wrists: Judgment
    balance: Judgment
    notes: list[str]


class Tempo(Model):
    """Clip-time tempo only: physical capture timing is unknown."""
    takeaway_start: Time | None
    top: Time | None
    impact: Time | None
    backswing_frames: int | None = Field(ge=0, le=10000)
    downswing_frames: int | None = Field(ge=0, le=10000)
    frame_basis: str
    backswing_to_downswing_ratio: Finite | None
    assessment: str | None
    confidence: Confidence


class KeyMoment(Model):
    label: str
    timestamp: Time | None
    interval: Interval | None
    inspection: str
    observation: str
    confidence: Confidence


class PositionDetail(Model):
    position_id: PositionID
    body: str
    club: str
    notes: list[str]


class CaptureAssessment(Model):
    view: str
    framing: str
    lighting_and_blur: str
    temporal_detail: str
    audio: str
    occlusions: list[str]
    filming_tips: list[str]


class NativeDetails(Model):
    coach_notes: str
    key_moments: list[KeyMoment]
    position_details: list[PositionDetail]
    club: ClubObservations
    body: BodyObservations
    ball_flight: Judgment
    impact_sound: Judgment
    tempo: Tempo
    capture: CaptureAssessment
    not_visible: list[str]


class NativeReport(Report):
    """Report 1.1: the 1.0 structure plus everything native video analysis can observe."""
    schema_version: Literal['1.1']
    native: NativeDetails


class Diagnostics(Model):
    model: str
    prompt_version: str = 'swing-coach-1.0'
    schema_version: str = '1.0'
    mode: str
    reasoning_effort: str
    simulated: bool
    latency_seconds: float = 0
    response_ids: list[str] = Field(default_factory=list)
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    estimated_cost_usd: float | None = None
    video_reads: list[dict] = Field(default_factory=list)
    tool_calls: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    validation_issues: list[str] = Field(default_factory=list)
    video_execution: str | None = None
    rounds: list[dict] = Field(default_factory=list)
    # Full non-media API record (requests, raw responses, report texts). Saved to the diagnostics
    # file only: too large for the polled job snapshot.
    _archive: dict = PrivateAttr(default_factory=lambda: {'requests': [], 'responses': [], 'report_texts': []})


class JobError(Model):
    code: str
    message: str
    recoverable: bool = True


class JobSnapshot(Model):
    analysis_id: str
    status: Literal['queued', 'preparing', 'analyzing', 'validating', 'completed', 'failed', 'cancelled']
    stage: str
    report: NativeReport | Report | None = None
    diagnostics: Diagnostics
    error: JobError | None = None
