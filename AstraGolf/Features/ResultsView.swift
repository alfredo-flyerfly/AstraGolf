import SwiftUI
import Charts

struct ResultsView: View {
    let saved: SavedSwing
    let videoURL: URL
    let store: SwingStore
    var reanalyze: (() -> Void)?
    @State private var playback: PlaybackController
    @State private var selectedEvidence: Evidence?
    @State private var exportURL: URL?
    @State private var error: String?
    @State private var seekRequest = UUID()
    init(saved: SavedSwing, videoURL: URL, store: SwingStore, reanalyze: (() -> Void)? = nil) {
        self.saved = saved; self.videoURL = videoURL; self.store = store; self.reanalyze = reanalyze
        _playback = State(initialValue: PlaybackController(url: videoURL))
    }
    private var report: SwingReport { saved.report }
    var body: some View {
        ScrollViewReader { proxy in
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                if saved.diagnostics.simulated {
                    Label("SIMULATED REPORT · Your swing was not assessed", systemImage: "flask.fill")
                        .font(.callout.bold()).foregroundStyle(.orange).padding().frame(maxWidth: .infinity, alignment: .leading)
                        .background(.orange.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                }
                SwingVideoPlayer(playback: playback, metadata: saved.metadata, poses: saved.poses,
                                 cameraAngle: report.camera_angle, addressTime: saved.diagnostics.simulated ? nil : report.positions.first(where: { $0.id == "P1" })?.timestamp,
                                 evidence: selectedEvidence).id("video")
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack {
                        ForEach(report.positions) { position in
                            Button {
                                if let time = position.timestamp { seek(time) }
                            } label: {
                                VStack { Text(position.id).font(.headline); Text(position.timestamp.map { String(format:"%.2fs",$0) } ?? "Not visible").font(.caption2) }
                                    .padding(10).background(.teal.opacity(0.12), in: RoundedRectangle(cornerRadius: 10))
                            }.disabled(position.timestamp == nil)
                        }
                    }
                }
                Text(report.summary).font(.title3)
                if let native = report.native { coachNotes(native) }
                if let primary = report.findings.first(where: { $0.id == report.primary_improvement }) {
                    findingSection("Primary improvement", findings: [primary])
                }
                findingSection("Strengths", findings: report.findings.filter { report.strengths.contains($0.id) })
                findingSection("Secondary improvements", findings: report.findings.filter { report.secondary_improvements.contains($0.id) })
                findingSection("Other observations", findings: report.findings.filter { !report.strengths.contains($0.id) && !report.secondary_improvements.contains($0.id) && $0.id != report.primary_improvement })
                if let native = report.native { nativeObservations(native) }
                VStack(alignment: .leading, spacing: 12) {
                    Text("Swing positions").font(.title2.bold())
                    ForEach(report.positions) { position in
                        DisclosureGroup {
                            Text(position.description)
                            ForEach(position.observations, id: \.self) { Text($0).font(.subheadline) }
                            ForEach(Array((report.native?.position_details ?? []).filter { $0.position_id == position.id }.enumerated()), id: \.offset) { _, detail in
                                if !detail.body.isEmpty { Text("Body: \(detail.body)").font(.subheadline) }
                                if !detail.club.isEmpty { Text("Club: \(detail.club)").font(.subheadline) }
                                ForEach(detail.notes, id: \.self) { Text($0).font(.subheadline).foregroundStyle(.secondary) }
                            }
                            Text("Confidence: \(confidence(position.confidence))").font(.caption).foregroundStyle(.secondary)
                            if let uncertainty = position.uncertainty { Text(String(format:"Timing interval: %.3f–%.3f s",uncertainty.start,uncertainty.end)).font(.caption) }
                            if let time = position.timestamp { Button("View this position") { seek(time) } }
                            evidenceButtons(position.evidence_ids)
                        } label: { Text("\(position.id) · \(position.visible ? "Visible" : "Not identified")") }
                    }
                }
                if report.native == nil || !report.measurements.isEmpty {
                VStack(alignment: .leading, spacing: 12) {
                    Text("Measurements").font(.title2.bold())
                    if report.measurements.isEmpty { Text("No supported numerical measurements in this report.").foregroundStyle(.secondary) }
                    MeasurementChart(measurements: report.measurements)
                    ForEach(report.measurements) { measurement in
                        DisclosureGroup {
                            Text(measurement.calculation_method)
                            Text(measurement.limitations.joined(separator:"\n")).font(.caption).foregroundStyle(.secondary)
                            Text("Confidence: \(confidence(measurement.confidence))").font(.caption)
                            if let time = measurement.timestamp ?? measurement.interval?.start { Button("View measurement frame") { seek(time) } }
                        } label: {
                            VStack(alignment: .leading) {
                                Text(measurement.name)
                                Text(measurement.value.map { "\($0.formatted(.number.precision(.fractionLength(2)))) \(measurement.unit.replacingOccurrences(of:"_",with:" "))" } ?? "Unavailable").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                }
                VStack(alignment: .leading, spacing: 16) {
                    Text("Practice plan").font(.title2.bold())
                    Text(report.practice_focus)
                    ForEach(report.drills) { drill in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(drill.title).font(.headline)
                            Text(drill.purpose).foregroundStyle(.secondary)
                            ForEach(Array(drill.instructions.enumerated()),id: \.offset) { i, step in Text("\(i+1). \(step)") }
                            Text(drill.repetitions).font(.subheadline.bold())
                            Text("Equipment: \(drill.equipment.joined(separator:", "))").font(.caption)
                            Text("Look for: \(drill.success_criteria.joined(separator:" "))").font(.subheadline).foregroundStyle(.teal)
                        }.padding().background(.quaternary.opacity(0.4),in:RoundedRectangle(cornerRadius:12))
                    }
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text("Confidence & limitations").font(.title2.bold())
                    Text("Video quality: \(report.video_quality.rating)")
                    ForEach(report.video_quality.limitations + report.analysis_limitations + saved.poses.warnings, id: \.self) { Text($0).font(.subheadline).foregroundStyle(.secondary) }
                    ForEach(report.follow_up_questions,id: \.self) { Text($0).font(.subheadline) }
                }
                if let native = report.native { captureSection(native) }
                DisclosureGroup("Analysis diagnostics") { DiagnosticsView(diagnostics: saved.diagnostics) }
                if let exportURL { ShareLink("Export analysis JSON", item: exportURL) }
                if let error { Text(error).foregroundStyle(.red) }
                if let reanalyze { Button("Reanalyze this swing", action: reanalyze).buttonStyle(.bordered) }
            }.padding()
        }
        .onChange(of: seekRequest) { _,_ in withAnimation { proxy.scrollTo("video", anchor: .top) } }
        }
        .navigationTitle("Swing report").navigationBarTitleDisplayMode(.inline)
        .task { do { exportURL = try await store.export(saved) } catch { self.error = error.localizedDescription } }
    }
    @ViewBuilder private func findingSection(_ title: String, findings: [Finding]) -> some View {
        if !findings.isEmpty {
            VStack(alignment: .leading, spacing: 12) {
                Text(title).font(.title2.bold())
                ForEach(findings) { finding in
                    VStack(alignment: .leading, spacing: 10) {
                        Text(finding.title).font(.headline)
                        Text(finding.description)
                        Text("Confidence: \(confidence(finding.confidence))").font(.caption).foregroundStyle(.secondary)
                        evidenceButtons(finding.evidence_ids)
                        if !finding.recommended_correction.isEmpty { Text(finding.recommended_correction).foregroundStyle(.teal) }
                        DisclosureGroup("Possible contributors & alternatives") {
                            Text(finding.potential_causes.joined(separator:"\n"))
                            Text(finding.alternative_explanations.joined(separator:"\n")).foregroundStyle(.secondary)
                            Text(finding.performance_effects.joined(separator:"\n"))
                        }.font(.subheadline)
                    }.padding().frame(maxWidth:.infinity,alignment:.leading).background(.teal.opacity(0.06),in:RoundedRectangle(cornerRadius:14))
                }
            }
        }
    }
    private func coachNotes(_ native: NativeDetails) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Coach's notes", systemImage: "quote.bubble").font(.headline)
            Text(native.coach_notes)
        }.padding().frame(maxWidth: .infinity, alignment: .leading).background(.teal.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
    }
    @ViewBuilder private func nativeObservations(_ native: NativeDetails) -> some View {
        if !native.key_moments.isEmpty {
            VStack(alignment: .leading, spacing: 10) {
                Text("Key moments").font(.title2.bold())
                ForEach(Array(native.key_moments.enumerated()), id: \.offset) { _, moment in
                    VStack(alignment: .leading, spacing: 4) {
                        Button {
                            if let time = moment.seekTime { seek(time) }
                        } label: {
                            Label("\(moment.label)\(moment.seekTime.map { String(format: " · %.2fs", $0) } ?? "")", systemImage: "play.circle").font(.headline)
                        }.disabled(moment.seekTime == nil)
                        Text(moment.observation)
                        Text("\(moment.inspection) · Confidence: \(confidence(moment.confidence))").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        VStack(alignment: .leading, spacing: 10) {
            Text("Tempo").font(.title2.bold())
            tempoView(native.tempo)
        }
        judgmentSection("Club", items: native.club.items, notes: native.club.notes)
        judgmentSection("Body", items: native.body.items, notes: native.body.notes)
        judgmentSection("Ball flight & impact sound", items: [("Ball flight", native.ball_flight), ("Impact sound", native.impact_sound)], notes: [])
    }
    @ViewBuilder private func tempoView(_ tempo: Tempo) -> some View {
        let marks: [(String, Double?)] = [("Takeaway", tempo.takeaway_start), ("Top", tempo.top), ("Impact", tempo.impact)]
        HStack {
            ForEach(marks, id: \.0) { label, time in
                Button {
                    if let time { seek(time) }
                } label: {
                    VStack { Text(label).font(.caption.bold()); Text(time.map { String(format: "%.2fs", $0) } ?? "—").font(.caption2) }
                        .padding(8).background(.teal.opacity(0.12), in: RoundedRectangle(cornerRadius: 8))
                }.disabled(time == nil)
            }
        }
        if tempo.backswing_frames != nil || tempo.downswing_frames != nil {
            Text("Backswing \(tempo.backswing_frames.map(String.init) ?? "?") frames · Downswing \(tempo.downswing_frames.map(String.init) ?? "?") frames")
        }
        if let ratio = tempo.backswing_to_downswing_ratio { Text("Clip-time ratio \(ratio.formatted(.number.precision(.fractionLength(1)))) : 1") }
        if let assessment = tempo.assessment { Text(assessment).font(.subheadline) }
        Text("\(tempo.frame_basis) Clip time, not real-world seconds. Confidence: \(confidence(tempo.confidence))").font(.caption).foregroundStyle(.secondary)
    }
    private func judgmentSection(_ title: String, items: [(String, Judgment)], notes: [String]) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(title).font(.title2.bold())
            ForEach(items, id: \.0) { label, judgment in
                VStack(alignment: .leading, spacing: 3) {
                    HStack {
                        Text(label).font(.headline)
                        Spacer()
                        if let time = judgment.seekTime {
                            Button { seek(time) } label: { Label(String(format: "%.2fs", time), systemImage: "play.circle").font(.caption) }
                        }
                    }
                    Text(judgment.assessment ?? "Not observable in this video.").foregroundStyle(judgment.assessment == nil ? .secondary : .primary)
                    if judgment.assessment != nil { Text("Confidence: \(confidence(judgment.confidence))").font(.caption).foregroundStyle(.secondary) }
                }
            }
            ForEach(notes, id: \.self) { Text($0).font(.subheadline) }
        }
    }
    private func captureSection(_ native: NativeDetails) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text("Camera & capture").font(.title2.bold())
            let capture = native.capture
            ForEach([("View", capture.view), ("Framing", capture.framing), ("Lighting & blur", capture.lighting_and_blur),
                     ("Temporal detail", capture.temporal_detail), ("Audio", capture.audio)], id: \.0) { label, text in
                Text("\(label): ").bold() + Text(text)
            }.font(.subheadline)
            ForEach(capture.occlusions, id: \.self) { Text("Occluded: \($0)").font(.subheadline).foregroundStyle(.secondary) }
            if !native.not_visible.isEmpty {
                Text("Could not see").font(.headline).padding(.top, 4)
                ForEach(native.not_visible, id: \.self) { Text($0).font(.subheadline).foregroundStyle(.secondary) }
            }
            if !capture.filming_tips.isEmpty {
                Text("Filming tips").font(.headline).padding(.top, 4)
                ForEach(capture.filming_tips, id: \.self) { Text($0).font(.subheadline) }
            }
        }
    }
    private func evidenceButtons(_ ids: [String]) -> some View {
        ForEach(report.evidence.filter { ids.contains($0.id) }) { evidence in
            Button {
                if let time = evidence.seekTime { seek(time, evidence: evidence) }
            } label: {
                Label(evidence.observation,systemImage:"play.circle").font(.subheadline).multilineTextAlignment(.leading)
            }.disabled(evidence.seekTime == nil)
        }
    }
    private func seek(_ time: Double, evidence: Evidence? = nil) {
        selectedEvidence = evidence; playback.seek(time); seekRequest = UUID()
    }
    private func confidence(_ value: Double) -> String { value >= 0.8 ? "High" : value >= 0.5 ? "Moderate" : "Low" }
}

private struct MeasurementChart: View {
    let measurements: [Measurement]
    var series: [Measurement] {
        let usable = measurements.filter { $0.value != nil && $0.timestamp != nil }
        guard let metric = usable.first?.metric_type else { return [] }
        return usable.filter { $0.metric_type == metric }.sorted { $0.timestamp! < $1.timestamp! }
    }
    var body: some View {
        if series.count > 1 {
            Text(series[0].name).font(.caption)
            Chart(series) { measurement in
                PointMark(x:.value("Playback seconds",measurement.timestamp!),y:.value(measurement.unit,measurement.value!))
            }.frame(height:160).chartXAxisLabel("Playback time (s)")
        }
    }
}

struct DiagnosticsView: View {
    let diagnostics: Diagnostics
    var body: some View {
        VStack(alignment:.leading,spacing:6) {
            Text("Model: \(diagnostics.model)")
            Text("Mode \(diagnostics.mode) · Reasoning \(diagnostics.reasoning_effort)")
            Text("Prompt: \(diagnostics.prompt_version) · Schema: \(diagnostics.schema_version)")
            Text(String(format:"Analysis latency: %.1f s",diagnostics.latency_seconds))
            Text("Tokens: \(diagnostics.input_tokens) input · \(diagnostics.output_tokens) output · \(diagnostics.reasoning_tokens) reasoning")
            Text("Video reads: \(diagnostics.video_reads.count)\(diagnostics.video_execution.map { " (\($0))" } ?? "") · Analytical calls: \(diagnostics.tool_calls.count)\(diagnostics.rounds.map { " · API rounds: \($0.count)" } ?? "")")
            Text(diagnostics.estimated_cost_usd.map { String(format:"Estimated API cost: $%.4f",$0) } ?? "API cost unavailable; configure pricing on the backend.")
            ForEach(diagnostics.warnings,id: \.self) { Text($0).foregroundStyle(.orange) }
        }.font(.caption).frame(maxWidth:.infinity,alignment:.leading)
    }
}
