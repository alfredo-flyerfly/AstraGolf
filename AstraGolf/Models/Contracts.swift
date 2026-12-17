import Foundation

enum AppIdentity {
    static let name = "SwingLab"
    static let promptVersion = "swing-coach-1.0"
}
struct SwingContext: Codable, Sendable {
    var camera_angle = "unknown"
    var handedness = "unknown"
    var club_type = "unknown"
    var specific_club = ""
    var handicap: Double?
    var typical_miss = ""
    var ball_flight = ""
    var strike_quality = ""
    var concern = ""
    var notes = ""
}
struct AnalysisConfiguration: Codable, Sendable {
    /// N: Astra's native video understanding only. A/B/C: tool-assisted comparison modes.
    var mode = "N"
    var reasoning_effort = "high"
    var mock = true
}
struct Landmark: Codable, Identifiable, Sendable, Equatable {
    let id: String
    let x: Double
    let y: Double
    let confidence: Double
}
struct PoseFrame: Codable, Sendable, Identifiable {
    let timestamp: Double
    let frame_id: String
    let landmarks: [Landmark]
    let quality: String
    var id: String { frame_id }
    func point(_ id: String, threshold: Double = 0.5) -> Landmark? {
        guard quality != "ambiguous", quality != "missing" else { return nil }
        return landmarks.first { $0.id == id && $0.confidence >= threshold }
    }
}
struct PoseSeries: Codable, Sendable {
    var coordinate_system = "oriented_top_left_normalized"
    var frames: [PoseFrame] = []
    var warnings: [String] = []
    func nearest(to time: Double, maxGap: Double = 0.075) -> PoseFrame? {
        guard let frame = frames.min(by: { abs($0.timestamp-time) < abs($1.timestamp-time) }),
              abs(frame.timestamp-time) <= maxGap,
              frame.quality != "missing", frame.quality != "ambiguous" else { return nil }
        return frame
    }
}
struct VideoMetadata: Codable, Sendable {
    var duration: Double
    var width: Int
    var height: Int
    var nominal_fps: Double
    var effective_fps: Double
    var frame_timestamps: [Double] = []
    var rotation_degrees: Double = 0
    var has_audio = false
    var timing_basis = "unknown"
    var timing_notes = ["Playback time only; original capture timing is not verified."]
    var complete_swing: Bool?
}
struct TimeIntervalValue: Codable, Sendable { var start: Double; var end: Double }
struct NormalizedPoint: Codable, Sendable { let x: Double; let y: Double }
struct Annotation: Codable, Sendable {
    let kind: String
    let points: [NormalizedPoint]
    let landmarks: [String]
    let label: String
}
struct SwingPosition: Codable, Identifiable, Sendable {
    let id: String
    var timestamp: Double?
    var uncertainty: TimeIntervalValue?
    let confidence: Double
    let description: String
    let observations: [String]
    let evidence_ids: [String]
    let visible: Bool
}
struct Measurement: Codable, Identifiable, Sendable {
    let id: String
    let metric_type: String
    let name: String
    let value: Double?
    let unit: String
    let timestamp: Double?
    let interval: TimeIntervalValue?
    let calculation_method: String
    let camera_requirements: [String]
    let confidence: Double
    let landmark_ids: [String]
    let limitations: [String]
    let source_tool_result_id: String
}
struct Evidence: Codable, Identifiable, Sendable {
    let id: String
    let source_type: String
    var timestamp: Double?
    var interval: TimeIntervalValue?
    let position_id: String?
    let observation: String
    let measurement_ids: [String]
    let relevant_landmarks: [String]
    let confidence: Double
    let annotations: [Annotation]
    var seekTime: Double? { timestamp ?? interval?.start }
}
struct Finding: Codable, Identifiable, Sendable {
    let id: String
    let title: String
    let category: String
    let finding_type: String
    let description: String
    let confidence: Double
    let priority: Int
    let position_ids: [String]
    let evidence_ids: [String]
    let potential_causes: [String]
    let alternative_explanations: [String]
    let performance_effects: [String]
    let recommended_correction: String
    let drill_ids: [String]
}
struct Drill: Codable, Identifiable, Sendable {
    let id: String
    let title: String
    let purpose: String
    let instructions: [String]
    let repetitions: String
    let equipment: [String]
    let success_criteria: [String]
    let finding_ids: [String]
}
struct VideoQuality: Codable, Sendable {
    let rating: String
    let limitations: [String]
    let complete_swing: Bool?
}
/// A qualitative visual or audio judgment from native video analysis; `assessment` is nil when not observable.
struct Judgment: Codable, Sendable {
    let assessment: String?
    let confidence: Double
    let timestamp: Double?
    let interval: TimeIntervalValue?
    var seekTime: Double? { timestamp ?? interval?.start }
}
struct ClubObservations: Codable, Sendable {
    let shaft_plane: Judgment
    let clubface: Judgment
    let club_path: Judgment
    let low_point: Judgment
    let strike: Judgment
    let notes: [String]
    var items: [(String, Judgment)] { [("Shaft plane", shaft_plane), ("Clubface", clubface), ("Club path", club_path), ("Low point", low_point), ("Strike", strike)] }
}
struct BodyObservations: Codable, Sendable {
    let posture: Judgment
    let pivot: Judgment
    let sequencing: Judgment
    let weight_shift: Judgment
    let head: Judgment
    let arms: Judgment
    let wrists: Judgment
    let balance: Judgment
    let notes: [String]
    var items: [(String, Judgment)] {
        [("Posture", posture), ("Pivot", pivot), ("Sequencing", sequencing), ("Weight shift", weight_shift),
         ("Head", head), ("Arms", arms), ("Wrists", wrists), ("Balance", balance)]
    }
}
/// Clip-time tempo only: physical capture timing is unknown.
struct Tempo: Codable, Sendable {
    let takeaway_start: Double?
    let top: Double?
    let impact: Double?
    let backswing_frames: Int?
    let downswing_frames: Int?
    let frame_basis: String
    let backswing_to_downswing_ratio: Double?
    let assessment: String?
    let confidence: Double
}
struct KeyMoment: Codable, Sendable {
    let label: String
    var timestamp: Double?
    var interval: TimeIntervalValue?
    let inspection: String
    let observation: String
    let confidence: Double
    var seekTime: Double? { timestamp ?? interval?.start }
}
struct PositionDetail: Codable, Sendable {
    let position_id: String
    let body: String
    let club: String
    let notes: [String]
}
struct CaptureAssessment: Codable, Sendable {
    let view: String
    let framing: String
    let lighting_and_blur: String
    let temporal_detail: String
    let audio: String
    let occlusions: [String]
    let filming_tips: [String]
}
/// Report 1.1 native block: everything Astra observed beyond the 1.0 structure.
struct NativeDetails: Codable, Sendable {
    let coach_notes: String
    var key_moments: [KeyMoment]
    let position_details: [PositionDetail]
    let club: ClubObservations
    let body: BodyObservations
    let ball_flight: Judgment
    let impact_sound: Judgment
    let tempo: Tempo
    let capture: CaptureAssessment
    let not_visible: [String]
}
extension NativeDetails {
    /// Mock fixtures only: rescale illustrative times to the clip.
    mutating func scaleTimes(by factor: Double) {
        for i in key_moments.indices {
            key_moments[i].timestamp = key_moments[i].timestamp.map { $0*factor }
            key_moments[i].interval = key_moments[i].interval.map { TimeIntervalValue(start: $0.start*factor, end: $0.end*factor) }
        }
    }
}
struct SwingReport: Codable, Sendable {
    let schema_version: String
    var analysis_id: String
    let summary: String
    var camera_angle: String
    var handedness: String
    var club_type: String
    let video_quality: VideoQuality
    var positions: [SwingPosition]
    let strengths: [String]
    let primary_improvement: String?
    let secondary_improvements: [String]
    let findings: [Finding]
    let measurements: [Measurement]
    var evidence: [Evidence]
    let drills: [Drill]
    let practice_focus: String
    let follow_up_questions: [String]
    let analysis_limitations: [String]
    /// Present in schema 1.1 (native mode) reports only; older saved reports decode with nil.
    var native: NativeDetails?

    func validate(duration: Double) throws {
        guard ["1.0", "1.1"].contains(schema_version), (schema_version == "1.1") == (native != nil),
              duration.isFinite, duration > 0 else { throw SwingError.invalidReport }
        let evidenceIDs = Set(evidence.map(\.id)), findingIDs = Set(findings.map(\.id))
        let measurementIDs = Set(measurements.map(\.id)), drillIDs = Set(drills.map(\.id))
        let positionIDs = Set(positions.map(\.id))
        guard evidenceIDs.count == evidence.count, findingIDs.count == findings.count,
              measurementIDs.count == measurements.count, drillIDs.count == drills.count,
              positionIDs.count == positions.count else { throw SwingError.invalidReport }
        func valid(_ t: Double?) -> Bool { t == nil || (t!.isFinite && t! >= 0 && t! <= duration) }
        func interval(_ value: TimeIntervalValue?) -> Bool {
            guard let value else { return true }
            return valid(value.start) && valid(value.end) && value.start <= value.end
        }
        var previous = -1.0, previousPosition = 0
        for p in positions {
            guard let n = Int(p.id.dropFirst()), p.id.hasPrefix("P"), (1...10).contains(n), n > previousPosition,
                  valid(p.timestamp), interval(p.uncertainty), p.visible == (p.timestamp != nil),
                  Set(p.evidence_ids).isSubset(of: evidenceIDs) else { throw SwingError.invalidReport }
            previousPosition = n
            if let t = p.timestamp { guard t >= previous else { throw SwingError.invalidReport }; previous = t }
        }
        for e in evidence {
            guard valid(e.timestamp), interval(e.interval), e.seekTime != nil,
                  Set(e.measurement_ids).isSubset(of: measurementIDs),
                  e.position_id == nil || positionIDs.contains(e.position_id!) else { throw SwingError.invalidReport }
        }
        for m in measurements {
            guard valid(m.timestamp), interval(m.interval), m.value == nil || m.value!.isFinite else { throw SwingError.invalidReport }
        }
        for f in findings {
            guard !f.evidence_ids.isEmpty, Set(f.evidence_ids).isSubset(of: evidenceIDs),
                  Set(f.position_ids).isSubset(of: positionIDs), Set(f.drill_ids).isSubset(of: drillIDs) else { throw SwingError.invalidReport }
        }
        guard Set(strengths + secondary_improvements + [primary_improvement].compactMap { $0 }).isSubset(of: findingIDs),
              drills.allSatisfy({ Set($0.finding_ids).isSubset(of: findingIDs) }) else { throw SwingError.invalidReport }
    }
}
enum JSONValue: Codable, Sendable {
    case string(String), number(Double), bool(Bool), object([String: JSONValue]), array([JSONValue]), null
    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if c.decodeNil() { self = .null }
        else if let x = try? c.decode(Bool.self) { self = .bool(x) }
        else if let x = try? c.decode(Double.self) { self = .number(x) }
        else if let x = try? c.decode(String.self) { self = .string(x) }
        else if let x = try? c.decode([String: JSONValue].self) { self = .object(x) }
        else { self = .array(try c.decode([JSONValue].self)) }
    }
    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        switch self {
        case .string(let x): try c.encode(x)
        case .number(let x): try c.encode(x)
        case .bool(let x): try c.encode(x)
        case .object(let x): try c.encode(x)
        case .array(let x): try c.encode(x)
        case .null: try c.encodeNil()
        }
    }
}
struct Diagnostics: Codable, Sendable {
    var model: String
    var prompt_version = AppIdentity.promptVersion
    var schema_version = "1.0"
    var mode: String
    var reasoning_effort: String
    var simulated: Bool
    var latency_seconds: Double = 0
    var response_ids: [String] = []
    var input_tokens = 0
    var cached_input_tokens = 0
    var output_tokens = 0
    var reasoning_tokens = 0
    var estimated_cost_usd: Double?
    var video_reads: [JSONValue] = []
    var tool_calls: [JSONValue] = []
    var warnings: [String] = []
    var validation_issues: [String] = []
    /// Optional so records saved before these fields existed still decode.
    var video_execution: String?
    var rounds: [JSONValue]?
}
struct JobError: Codable, Sendable { let code: String; let message: String; let recoverable: Bool }
struct JobSnapshot: Codable, Sendable {
    let analysis_id: String
    let status: String
    let stage: String
    let report: SwingReport?
    let diagnostics: Diagnostics
    let error: JobError?
}
enum SwingError: LocalizedError {
    case message(String), invalidReport
    var errorDescription: String? {
        switch self {
        case .message(let text): return text
        case .invalidReport: return "The report contains invalid timestamps or evidence references. Please retry."
        }
    }
}
