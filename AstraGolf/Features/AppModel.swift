import Foundation
import Observation

@MainActor @Observable
final class DeveloperSettings {
    var backendURL: String { didSet { defaults.set(backendURL, forKey: "backendURL") } }
    var mock: Bool { didSet { defaults.set(mock, forKey: "mock") } }
    var mode: String { didSet { defaults.set(mode, forKey: "mode") } }
    var reasoning: String { didSet { defaults.set(reasoning, forKey: "reasoning") } }
    @ObservationIgnored private let defaults: UserDefaults
    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        backendURL = defaults.string(forKey: "backendURL") ?? "http://localhost:8000"
        mock = defaults.object(forKey: "mock") as? Bool ?? true
        // Native mode became the default (settings version 2): switch an earlier saved default once.
        if defaults.integer(forKey: "settingsVersion") < 2 {
            defaults.set("N", forKey: "mode"); defaults.set(2, forKey: "settingsVersion")
        }
        mode = defaults.string(forKey: "mode") ?? "N"
        reasoning = defaults.string(forKey: "reasoning") ?? "high"
    }
    var configuration: AnalysisConfiguration { AnalysisConfiguration(mode: mode, reasoning_effort: reasoning, mock: mock) }
}

@MainActor @Observable
final class AppModel {
    let settings = DeveloperSettings()
    let store: SwingStore
    private let videos: VideoProcessingService
    private let poseService: PoseEstimationService
    private let api: AnalysisAPI
    var history: [SavedSwing] = []
    var thumbnails: [UUID: URL] = [:]
    var source: URL?
    var sourceMetadata: VideoMetadata?
    var context = SwingContext()
    var trimStart = 0.0
    var trimEnd = 3.0
    var busy = false
    var stage = ""
    var error: String?
    var completed: SavedSwing?
    var showImport = false
    var lastDiagnostics: Diagnostics?
    @ObservationIgnored private var task: Task<Void, Never>?

    init(store: SwingStore = SwingStore(), videos: VideoProcessingService = VideoProcessingService(), poseService: PoseEstimationService = PoseEstimationService(), api: AnalysisAPI = AnalysisAPI()) {
        self.store = store; self.videos = videos; self.poseService = poseService; self.api = api
    }
    func refresh() async {
        await videos.cleanupStaleTemporaryFiles()
        do {
            history = try await store.list()
            for item in history { thumbnails[item.id] = await store.thumbnailURL(item.id) }
            lastDiagnostics = history.first?.diagnostics
        } catch { self.error = "Could not read swing history: \(error.localizedDescription)" }
    }
    func importMovie(_ url: URL) async {
        busy = true; stage = "Preparing video"; error = nil; completed = nil
        do {
            let metadata = try await videos.metadata(url, includeFrameTimes: false)
            await videos.removeTemporary(source)
            source = url; sourceMetadata = metadata
            trimStart = 0; trimEnd = min(metadata.duration, 10)
        } catch { self.error = error.localizedDescription; await videos.removeTemporary(url) }
        busy = false
    }
    func beginNew() {
        completed = nil; error = nil; context = SwingContext(); showImport = true
    }
    func reanalyze(_ saved: SavedSwing) async {
        completed = nil; error = nil
        let url = await store.videoURL(saved.id)
        await importMovie(url)
        context = saved.context
        showImport = true
    }
    func analyze() {
        guard !busy, let source else { return }
        let configuration = settings.configuration, baseURL = settings.backendURL, context = context
        let start = trimStart, end = trimEnd
        busy = true; error = nil; completed = nil
        task = Task {
            var prepared: PreparedVideo?
            let began = Date()
            do {
                stage = "Preparing video"
                let video = try await videos.prepare(source, start: start, end: end)
                prepared = video
                try Task.checkCancellation()
                var poses = PoseSeries()
                if configuration.mode != "A" || configuration.mock {
                    stage = "Measuring body movement"
                    do { poses = try await poseService.estimate(video: video.url, metadata: video.metadata) }
                    catch is CancellationError { throw CancellationError() }
                    catch { poses.warnings = ["Pose estimation unavailable: \(error.localizedDescription)"] }
                }
                try Task.checkCancellation()
                let job: JobSnapshot
                if configuration.mock {
                    stage = "Loading simulated coaching report"
                    job = try MockAnalysisService().analyze(metadata: video.metadata, context: context, configuration: configuration)
                } else {
                    job = try await api.analyze(baseURL: baseURL, video: video, poses: poses, context: context, configuration: configuration) { [weak self] text in
                        await MainActor.run { self?.stage = text }
                    }
                }
                try Task.checkCancellation()
                stage = "Generating coaching report"
                guard let report = job.report else { throw SwingError.invalidReport }
                var diagnostics = job.diagnostics
                if configuration.mock { diagnostics.latency_seconds = Date().timeIntervalSince(began) }
                diagnostics.warnings.append(contentsOf: poses.warnings)
                let saved = try await store.save(video: video.url, thumbnail: video.thumbnail, context: context, metadata: video.metadata, poses: poses, report: report, diagnostics: diagnostics)
                completed = saved; lastDiagnostics = diagnostics
                await refresh()
            } catch is CancellationError { stage = "Cancelled — your video is ready to retry" }
            catch {
                if Task.isCancelled { stage = "Cancelled — your video is ready to retry" }
                else { self.error = error.localizedDescription }
            }
            await videos.removeTemporary(prepared?.url)
            busy = false; task = nil
        }
    }
    func cancel() { task?.cancel() }
    func delete(_ saved: SavedSwing) async {
        do { try await store.delete(saved.id); await refresh() }
        catch { self.error = error.localizedDescription }
    }
}
