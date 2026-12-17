import Foundation

struct MockAnalysisService: Sendable {
    func analyze(metadata: VideoMetadata, context: SwingContext, configuration: AnalysisConfiguration) throws -> JobSnapshot {
        let fixture = configuration.mode == "N" ? "mock-report-native" : "mock-report"
        guard let url = Bundle.main.url(forResource: fixture, withExtension: "json") else { throw SwingError.message("Bundled mock report is missing.") }
        var report = try JSONDecoder().decode(SwingReport.self, from: Data(contentsOf: url))
        report.analysis_id = UUID().uuidString
        report.camera_angle = context.camera_angle
        report.handedness = context.handedness
        report.club_type = context.club_type
        for i in report.positions.indices { report.positions[i].timestamp = report.positions[i].timestamp.map { $0*metadata.duration/3 } }
        for i in report.evidence.indices { report.evidence[i].timestamp = report.evidence[i].timestamp.map { $0*metadata.duration/3 } }
        report.native?.scaleTimes(by: metadata.duration/3)
        try report.validate(duration: metadata.duration)
        return JobSnapshot(analysis_id: report.analysis_id, status: "completed", stage: "Completed", report: report,
                           diagnostics: Diagnostics(model: "simulated-fixture", prompt_version: configuration.mode == "N" ? "swing-coach-native-1.0" : AppIdentity.promptVersion,
                                                    schema_version: report.schema_version, mode: configuration.mode, reasoning_effort: configuration.reasoning_effort, simulated: true), error: nil)
    }
}
