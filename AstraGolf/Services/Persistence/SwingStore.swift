import Foundation

struct SavedSwing: Codable, Identifiable, Sendable {
    let id: UUID
    let createdAt: Date
    let context: SwingContext
    let metadata: VideoMetadata
    let poses: PoseSeries
    let report: SwingReport
    let diagnostics: Diagnostics
}

actor SwingStore {
    let root: URL
    init(root: URL? = nil) {
        self.root = root ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0].appendingPathComponent("SwingLab", isDirectory: true)
    }
    func list() throws -> [SavedSwing] {
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        return try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
            .filter { UUID(uuidString: $0.lastPathComponent) != nil }
            .map { try JSONDecoder().decode(SavedSwing.self, from: Data(contentsOf: $0.appendingPathComponent("record.json"))) }
            .sorted { $0.createdAt > $1.createdAt }
    }
    func save(video: URL, thumbnail: Data?, context: SwingContext, metadata: VideoMetadata, poses: PoseSeries, report: SwingReport, diagnostics: Diagnostics) throws -> SavedSwing {
        try report.validate(duration: metadata.duration)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let record = SavedSwing(id: UUID(), createdAt: Date(), context: context, metadata: metadata, poses: poses, report: report, diagnostics: diagnostics)
        let staging = root.appendingPathComponent("pending-\(record.id.uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: staging, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: staging) }
        try FileManager.default.copyItem(at: video, to: staging.appendingPathComponent("video.mp4"))
        try JSONEncoder().encode(record).write(to: staging.appendingPathComponent("record.json"), options: .atomic)
        if let thumbnail { try thumbnail.write(to: staging.appendingPathComponent("thumbnail.jpg"), options: .atomic) }
        try FileManager.default.moveItem(at: staging, to: directory(record.id))
        return record
    }
    func directory(_ id: UUID) -> URL { root.appendingPathComponent(id.uuidString, isDirectory: true) }
    func videoURL(_ id: UUID) -> URL { directory(id).appendingPathComponent("video.mp4") }
    func thumbnailURL(_ id: UUID) -> URL { directory(id).appendingPathComponent("thumbnail.jpg") }
    func delete(_ id: UUID) throws {
        try FileManager.default.removeItem(at: directory(id))
        let export = FileManager.default.temporaryDirectory.appendingPathComponent("SwingLab-\(id).json")
        if FileManager.default.fileExists(atPath: export.path) { try FileManager.default.removeItem(at: export) }
    }
    func export(_ record: SavedSwing) throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("SwingLab-\(record.id).json")
        let encoder = JSONEncoder(); encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(record).write(to: url, options: .atomic)
        return url
    }
}
